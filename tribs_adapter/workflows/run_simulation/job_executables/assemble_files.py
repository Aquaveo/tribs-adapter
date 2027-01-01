#!/opt/tethys-python
"""
********************************************************************************
* Name: assemble_files.py
* Author: nswain
* Created On: December 28, 2023
* Copyright: (c) Aquaveo 2023
********************************************************************************
"""
import os
import shutil

from tribs_adapter.io.input_file import FileDatabasePathCollection
from tribs_adapter.io.util import relink_station_files
from tribs_adapter.resources import Dataset
from tribs_adapter.workflows.job import workflow_step_job_that_stops_the_dag
from tribs_adapter.workflows.run_simulation.input_check import missing_input_files
from tribs_adapter.workflows.run_simulation.run_period import DATE_FORMAT, resolve_run_period, station_data_period
from tribs_adapter.workflows.utilities import safe_str, get_tribspar_executable_path


# A failed assembly must stop the DAG: the next job runs tRIBS on the model this one makes
@workflow_step_job_that_stops_the_dag
def main(
    resource_db_session, model_db_session, resource, workflow, step, gs_private_url, gs_public_url, resource_class,
    workflow_class, params_json, params_file, cmd_args, extra_args
):
    def _get_entered_scenario(params, params_key, available, name):
        """Used to get the entered scenario from the form values entered.

        Arguments:
            params (dict):  Parameters from the scenario options step, holding the chosen scenario on the form.
            params_key (str):  Key holding the scenario in the params form values.
            available (list):  List of available scenarios of the type to look up.
            name (str):  Name of the dataset type, used in printing debugging statements.

        Returns:
            The Scenario (if found), else None
        """
        entered_scenario = None
        entered_values = params['form-values']['value'][params_key]
        if entered_values:
            entered_name, entered_id = entered_values[0].rsplit(':', 1)  # Form values are <scenario name>:<scenario id>
            for scenario in available:
                # Check if the dataset name matches the first chosen option
                if scenario.name == entered_name and str(scenario.id) == entered_id:
                    entered_scenario = scenario
        print(f'{name}:\n{entered_scenario}')
        if not entered_scenario:
            # Print an error message if we couldn't find a dataset for this type
            error_str = f'Error finding {name}'
            error_str = error_str if not entered_values else error_str + ' ' + entered_values[0]
            print(error_str)
        return entered_scenario

    def _update_scenario_startdate_and_runtime(session, scenario):
        """Checks the scenario's STARTDATE and RUNTIME against its rain and weather data (GAUGESTATIONS and
        HYDROMETSTATIONS) and changes them only where the data does not cover them (see ``resolve_run_period``).

        Args:
            scenario (Scenario): The scenario to update.
        """
        data_start, data_end = station_data_period(session, scenario)
        print(f'Rain and weather data: {data_start:{DATE_FORMAT}} to {data_end:{DATE_FORMAT}}')

        startdate = scenario.input_file.get_value('STARTDATE')
        runtime = scenario.input_file.get_value('RUNTIME')
        period = resolve_run_period(startdate, runtime, data_start, data_end)
        for note in period.notes:
            print(f'WARNING: {note}')

        # A scenario the data covers is left as it is
        if period.startdate == startdate and period.runtime == runtime:
            return
        scenario.input_file = scenario.input_file.set_value('STARTDATE', period.startdate)
        scenario.input_file = scenario.input_file.set_value('RUNTIME', period.runtime)
        session.commit()

    def _update_scenario_parallel_settings(session, scenario, pp_dataset_id):
        """Modifies the scenario for parallel behind the scenes, adding the graph file and output cards as well.

        Adds the "PARALLELMODE" card if necessary.
        Adds the "GRAPHOPTION" and "GRAPHFILE" if necessary.
        Adds the "OUTFILENAME" and "OUTHYDROFILENAME" if necessary.

        Args:
            session (Session): The db session.
            scenario (Scenario): The scenario being set up to run.
            pp_dataset_id (str): The parallel partitioning dataset id.
        """
        # Force to be parallel mode, and set default for GRAPHOPTION
        scenario.input_file = scenario.input_file.set_value('PARALLELMODE', 1)
        scenario.input_file = scenario.input_file.set_value('GRAPHOPTION', 0)

        # Get the METIS dataset, look for the .reach file, and update GRAPHOPTION and GRAPHFILE if found
        pp_dataset = session.query(Dataset).get(pp_dataset_id)
        if not pp_dataset:
            raise RuntimeError(f"Dataset with id {pp_dataset_id} not found.")
        pp_client = pp_dataset.file_collection_client
        for file in pp_client.files:
            if file.endswith(".reach"):
                scenario.input_file = scenario.input_file.set_value('GRAPHOPTION', 1)
                scenario.input_file = scenario.input_file.set_value('GRAPHFILE', f'Output/Mesh/{file}')

        # Get the output cards, and enter a value
        outfilename = FileDatabasePathCollection(
            file_database_paths=[], path=f'Output/voronoi/{safe_str(scenario.name)}'
        )
        outhydrofilename = FileDatabasePathCollection(
            file_database_paths=[], path=f'Output/hyd/{safe_str(scenario.name)}'
        )
        scenario.input_file = scenario.input_file.set_value('OUTFILENAME', outfilename)
        scenario.input_file = scenario.input_file.set_value('OUTHYDROFILENAME', outhydrofilename)

        # Commit to save any changes
        session.commit()

    # ==================================================================================================================
    print("\n\nRun Assemble Files...\n\n")
    tf_files_dir = os.path.join(os.getcwd(), 'tRIBS')
    if os.path.exists(tf_files_dir):
        shutil.rmtree(tf_files_dir)
    os.mkdir(tf_files_dir)
    print(f'Storing files temporarily in:  {tf_files_dir}')

    # 1 - Get the available scenarios
    scenario_step = workflow.get_step_by_name("Select a Scenario")
    print('\nGetting available scenarios....\n')
    available_scenarios = resource.scenarios
    print(f'Available scenarios = {available_scenarios}')

    # 2 - Get the entered scenario
    print('\nGettig Scenario to process...\n')
    params = scenario_step.get_parameters()
    entered_scenario = _get_entered_scenario(params, 'scenarios', available_scenarios, 'scenario')
    print(f'Entered scenario = {entered_scenario.name}:  {entered_scenario}')

    # 3 - Modify the scenario STARTDATE, RUNTIME, and parallel settings
    pp_step = workflow.get_step_by_name("Select a Parallel Partitioning Dataset")
    pp_dataset = pp_step.get_parameter('form-values')['parallel_partitioning_dataset']
    pp_dataset_id = pp_dataset.split(':')[1]

    _update_scenario_startdate_and_runtime(resource_db_session, entered_scenario)
    _update_scenario_parallel_settings(resource_db_session, entered_scenario, pp_dataset_id)
    # Model Control hides POINTFILENAME; with OPTMESHINPUT 8 tRIBS reads the points file of the scenario's TIN
    if entered_scenario.link_point_file_from_tin():
        resource_db_session.commit()
        print(f"POINTFILENAME set from the TIN: {entered_scenario.input_file.get_value('POINTFILENAME').path}")

    # 4 - Write scenario data
    if entered_scenario:
        entered_scenario.export(tf_files_dir)

        # GRAPHFILE is a bare path with no dataset link, so export() does not copy it. Copy the METIS .reach file
        # to where GRAPHFILE points; tRIBS does not check that the file opened and aborts on a missing one.
        pp_client = resource_db_session.query(Dataset).get(pp_dataset_id).file_collection_client
        mesh_dir = os.path.join(tf_files_dir, 'Output', 'Mesh')
        os.makedirs(mesh_dir, exist_ok=True)
        for file in pp_client.files:
            if file.endswith('.reach'):
                pp_client.export_item(item=file, target=mesh_dir)

        # The run job expects tRIBS.in; imported scenarios keep their original input file name
        exported_name = entered_scenario.input_file.file_name or 'tRIBS.in'
        if exported_name != 'tRIBS.in':
            os.replace(os.path.join(tf_files_dir, exported_name), os.path.join(tf_files_dir, 'tRIBS.in'))

        # Make the output directories if they don't exist
        if not os.path.exists(os.path.join(tf_files_dir, 'Output')):
            os.mkdir(os.path.join(tf_files_dir, 'Output'))
        if not os.path.exists(os.path.join(tf_files_dir, 'Output', 'voronoi')):
            os.mkdir(os.path.join(tf_files_dir, 'Output', 'voronoi'))
        if not os.path.exists(os.path.join(tf_files_dir, 'Output', 'hyd')):
            os.mkdir(os.path.join(tf_files_dir, 'Output', 'hyd'))
    else:
        msg = 'ERROR:  No scenario found.  Quitting.'
        print(msg)
        raise RuntimeError(msg)

    # 5 - Point the station files (.sdf) at their data files (.mdf) in the model's folders
    print('\nCleaning up tRIBSmodel input files...\n')
    relinked = relink_station_files(tf_files_dir)
    print(f'Station rows pointed at their data files: {relinked}')

    # 6 - Look for some common issues
    # RAINSOURCE:
    rainsource = entered_scenario.input_file.get_value('RAINSOURCE')
    if rainsource in [1, 2]:
        rainfile = entered_scenario.input_file.get_value('RAINFILE')
        if rainfile == '' or rainfile is None:
            raise ValueError("ERROR:  parameter RAINFILE has not been entered.")
        rainextension = entered_scenario.input_file.get_value('RAINSOURCE')
        if rainextension == '' or rainextension is None:
            raise ValueError("ERROR:  parameter RAINEXTENSION has not been entered.")
    # OPTBEDROCK
    optbedrock = entered_scenario.input_file.get_value('OPTBEDROCK')
    if optbedrock == 0:
        depthtobedrock = entered_scenario.input_file.get_value('DEPTHTOBEDROCK')
        if depthtobedrock == '' or depthtobedrock is None:
            raise ValueError("ERROR:  parameter DEPTHTOBEDROCK has not been entered.  Required for OPTBEDROCK = 0")
    elif optbedrock == 1:
        bedrockfile = entered_scenario.input_file.get_value('BEDROCKFILE')
        if bedrockfile == '' or bedrockfile is None:
            raise ValueError("ERROR:  parameter BEDROCKFILE has not been entered.  Required for OPTBEDROCK = 1")
    # OPTMESHINPUT
    optmeshinput = entered_scenario.input_file.get_value('OPTMESHINPUT')
    if optmeshinput in (2, 8):
        pointfilename = entered_scenario.input_file.get_value('POINTFILENAME')
        if pointfilename == '' or pointfilename is None:
            raise ValueError(
                f"ERROR:  parameter POINTFILENAME has not been entered.  Required for OPTMESHINPUT = {optmeshinput}."
            )
    # OPTLANDUSE
    optlanduse = entered_scenario.input_file.get_value('OPTLANDUSE')
    if optlanduse == 1:
        lugrid = entered_scenario.input_file.get_value('LUGRID')
        if lugrid == '' or lugrid is None:
            raise ValueError("ERROR:  parameter LUGRID has not been entered.  Required for OPTLANDUSE = 1.")
    # OPTSOILTYPE
    optsoiltype = entered_scenario.input_file.get_value('OPTSOILTYPE')
    if optsoiltype == 1:
        scgrid = entered_scenario.input_file.get_value('SCGRID')
        if scgrid == '' or scgrid is None:
            raise ValueError("ERROR:  parameter SCGRID has not been entered.  Required for OPTSOILTYPE = 1.")

    # 7 Copy tRIBSpar to the same folder
    shutil.copy2(get_tribspar_executable_path(), os.path.join(tf_files_dir, 'tRIBSpar'))

    # 8 - Stop here when a file the control file names is missing: tRIBS would ask for it, and wait, without end
    missing = missing_input_files(os.path.join(tf_files_dir, 'tRIBS.in'))
    if missing:
        raise RuntimeError(
            'ERROR:  tRIBS cannot start, the control file names files that are not in the model:\n' +
            '\n'.join(f'  {file}' for file in missing) +
            '\nLink a dataset to each of these cards in Model Control (Files And Pathnames).'
        )

    print('\n\nScript assemble_files completed with normal execution.\n\n')

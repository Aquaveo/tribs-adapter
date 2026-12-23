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

from tethysext.atcore.services.resource_workflows.decorators import workflow_step_job
from tribs_adapter.workflows.run_simulation.assembly import assemble_model
from tribs_adapter.workflows.utilities import get_tribspar_executable_path


@workflow_step_job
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
    if not entered_scenario:
        msg = 'ERROR:  No scenario found.  Quitting.'
        print(msg)
        raise RuntimeError(msg)
    print(f'Entered scenario = {entered_scenario.name}:  {entered_scenario}')

    # 3 - Write the model
    assemble_model(resource_db_session, entered_scenario, tf_files_dir)

    # 4 - Copy tRIBSpar to the same folder
    shutil.copy2(get_tribspar_executable_path(), os.path.join(tf_files_dir, 'tRIBSpar'))

    print('\n\nScript assemble_files completed with normal execution.\n\n')

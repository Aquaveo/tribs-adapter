#!/opt/tethys-python
"""
********************************************************************************
* Name: create_realization.py
* Author: nswain
* Created On: December 28, 2023
* Copyright: (c) Aquaveo 2023
********************************************************************************
Creates the Realization from the output of the run_tribs job (tRIBSpar run under openmpiscript in the parallel
universe), which transfers its Output/ folder into this job's working directory.
"""
import os

from tethys_dataset_services.engines.geoserver_engine import GeoServerSpatialDatasetEngine
from tethysext.atcore.services.resource_workflows.decorators import workflow_step_job
from tethysext.atcore.utilities import parse_url
from tribs_adapter.common.dataset_types import DatasetTypes
from tribs_adapter.resources import Realization
from tribs_adapter.services.tribs_spatial_manager import TribsSpatialManager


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
    print("\n\nCreate Realization from tRIBS output...\n\n")

    # 1 - Model root is the job's working directory: transfer_input_files drops the run_tribs job's Output/ here,
    #     matching the Output/... paths of the output cards in the scenario's input file.
    project_dir = os.getcwd()
    output_dir = os.path.join(project_dir, 'Output')
    if not os.path.isdir(output_dir):
        raise FileNotFoundError(f'Output/ was not transferred from the run_tribs job into {project_dir}.')
    print('tRIBS output files:')
    for root, _, files in os.walk(output_dir):
        for f in sorted(files):
            print(f'    {os.path.relpath(os.path.join(root, f), project_dir)}')

    # 2 - Create Realization
    # Get the entered scenario
    print('\nGetting Scenario to add Realization...\n')
    scenario_step = workflow.get_step_by_name("Select a Scenario")
    print('\nGetting available scenarios....\n')
    available_scenarios = resource.scenarios
    print(f'Available scenarios = {available_scenarios}')
    params = scenario_step.get_parameters()

    # Get spatial manager for visualization
    url = parse_url(gs_private_url)
    public_url = parse_url(gs_public_url)
    geoserver_engine = GeoServerSpatialDatasetEngine(
        endpoint=url.endpoint,
        username=url.username,
        password=url.password,
        public_endpoint=public_url.endpoint,
    )
    spatial_manager = TribsSpatialManager(geoserver_engine)

    entered_scenario = _get_entered_scenario(params, 'scenarios', available_scenarios, 'scenario')
    # Realization.init reads scenario.srid for the spatial output datasets. Scenarios made with "New Scenario" in
    # the app have none, so fall back to the SRID of the scenario's TIN (the mesh the output is on).
    if not entered_scenario.srid:
        tin_srids = [
            d.srid for d in entered_scenario.linked_datasets
            if d.dataset_type == DatasetTypes.TRIBS_TIN and d.srid
        ]
        if not tin_srids:
            raise ValueError(
                f'Scenario "{entered_scenario.name}" has no SRID and no linked TIN dataset with one.'
            )
        print(f'Scenario has no SRID; using the TIN dataset SRID {tin_srids[0]}.')
        entered_scenario.srid = tin_srids[0]
    print(f'Entered scenario = {entered_scenario.name}:  {entered_scenario}')
    print('Creating Realization....')

    realization = Realization.new(
        session=resource_db_session,
        name=f'{workflow.name}',
        description=f'For scenario {entered_scenario.name}',
        created_by=resource.created_by,
        scenario=entered_scenario,
        model_root=project_dir,
        spatial_manager=spatial_manager,
    )

    # Update the organizations to be the same as the entered scenario
    # (If you don't do this, users can't view it on the Realizations resource page)
    realization.organizations = entered_scenario.organizations

    # The output that could be collected is kept, but not all of it is there or it is drawn on the wrong mesh
    if realization.output_problems:
        resource_db_session.commit()  # the realization is kept, with its organizations
        raise RuntimeError(
            f'The output of the run was not all collected for realization "{realization.name}": '
            + ' '.join(realization.output_problems)
        )

    print(f'Realization created for workflow {workflow.name}, scenario {entered_scenario.name}.')

    print('\n\nScript create_realization completed with normal execution.\n\n')

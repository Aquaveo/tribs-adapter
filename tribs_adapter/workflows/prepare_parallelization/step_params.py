import os
import logging
import param
from tribs_adapter.common.dataset_types import DatasetTypes
from tribs_adapter.resources.dataset import Dataset
from tethysext.atcore.models.app_users.resource_workflow import ResourceWorkflow

log = logging.getLogger(f'tethys.{__name__}')


def get_num_reach(dataset, session):
    """Return the TIN's reach count, computing and saving it for TINs made before num_reach existed."""
    num_reach = dataset.get_attribute('num_reach')
    if num_reach is not None:
        return num_reach
    client = dataset.file_collection_client
    reach_files = [f for f in client.files if f.endswith('.reach')]
    if not reach_files:
        return None
    with open(os.path.join(client.path, reach_files[0]), 'r') as file:
        num_reach = sum(1 for _ in file)
    dataset.set_attribute('num_reach', num_reach)
    session.commit()
    return num_reach


class DatasetParam(param.Parameterized):
    """
    Param form that defines the form in the Select Datasets step
    """
    def __init__(self, *args, **kwargs):
        # Pop these to avoid warning messages.
        self._request = kwargs.pop('request', None)
        self._session = kwargs.pop('session', None)
        self._resource = kwargs.pop('resource', None)
        super().__init__(*args, **kwargs)
        self.set_data_options()

    def set_data_options(self):
        tin_options = [
            f'{dataset.name}:{dataset.id}'
            for dataset in self._resource.datasets
            if dataset.dataset_type is DatasetTypes.TRIBS_TIN
            and (get_num_reach(dataset, self._session) or 0) > 1
        ]
        self.param.add_parameter(
            'tin_dataset',
            param.Selector(
                label='TIN Dataset (only TINs with more than one reach are listed)',
                doc='Select a TIN dataset to use for parallel partitioning.',
                objects=tin_options,
                check_on_set=True,
                allow_None=False,
                precedence=1
            )
        )
        stream_options = ['None']
        stream_options.extend([
            f'{dataset.name}:{dataset.id}'
            for dataset in self._resource.datasets if dataset.dataset_type is DatasetTypes.FEATURES_SHAPEFILE
        ])
        self.param.add_parameter(
            'stream_dataset',
            param.Selector(
                label='Stream Dataset (optional)',
                doc='Select a stream dataset to overlay on the partition graph for additional context.',
                objects=stream_options,
                check_on_set=True,
                allow_None=True,
                precedence=2
            )
        )


class ModelSetupParam(param.Parameterized):
    """
    Param form that defines the form in the Model Setup step
    """
    def __init__(self, *args, **kwargs):
        # Pop these to avoid warning messages.
        self._request = kwargs.pop('request', None)
        self._session = kwargs.pop('session', None)
        self._resource = kwargs.pop('resource', None)
        super().__init__(*args, **kwargs)
        self.set_data_options()

    def set_data_options(self):
        mode_options = ['Surface', 'Surface-Subsurface']
        self.param.add_parameter(
            'mode',
            param.Selector(
                label='Mode',
                doc='Select the parallel partitioning approach.',
                objects=mode_options,
                default=mode_options[0],
                precedence=1,
                check_on_set=True,
                allow_None=False
            )
        )

        workflow_id = self._request.path.split('/step')[0].split('/')[-1]
        workflow = self._session.query(ResourceWorkflow).get(workflow_id)
        tin_value = workflow.get_step_by_name('Select Datasets').get_parameter('form-values').get('tin_dataset')
        tin_dataset = self._session.query(Dataset).get(tin_value.split(':')[-1])
        # The Select Datasets step only offers TINs with more than one reach. min() keeps the bounds valid for
        # workflows that picked a single-reach TIN before that filter existed.
        num_reach = int(get_num_reach(tin_dataset, self._session) or 1)
        num_processor_min = min(num_reach, 2)
        num_processor_max = min(num_reach, 256)
        self.param.add_parameter(
            'num_processor',
            param.Integer(
                default=num_processor_min,
                bounds=(num_processor_min, num_processor_max),
                label=f"Number of Processors (Input a number between {num_processor_min} and {num_processor_max})",
                doc=f"Input a number between {num_processor_min} and {num_processor_max}",
                precedence=2,
                allow_None=False,
            )
        )

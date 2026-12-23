from __future__ import annotations
import json

from tribs_adapter.io import input_file as tribs_6
from tribs_adapter.io.legacy import input_file as tribs_5

# The tRIBS versions a stored input file can be for, and the model that reads each
TRIBS_5 = 5
TRIBS_6 = 6
INPUT_FILE_MODELS = {TRIBS_5: tribs_5.tRIBSInput, TRIBS_6: tribs_6.tRIBSInput}


class InputFileAttrMixin:
    """Mixin for Resources that have a tRIBS Input File."""
    @property
    def tribs_version(self) -> int:
        """The tRIBS version the Resource's input file is for. Resources stored before the tRIBS 6 upgrade carry no
        version and are tRIBS 5."""
        return int(self.get_attribute('tribs_version', TRIBS_5))

    @property
    def input_file(self) -> tribs_6.tRIBSInput | tribs_5.tRIBSInput:
        """Get tRIBS Input File data for the Resource, in the model of its tRIBS version."""
        j = self.get_attribute('input_file', None)
        if j is None:
            return None
        d = json.loads(j)
        return INPUT_FILE_MODELS[self.tribs_version](**d)

    @input_file.setter
    def input_file(self, value: tribs_6.tRIBSInput | tribs_5.tRIBSInput):
        """Set tRIBS Input File data for the Resource. The model given decides the Resource's tRIBS version."""
        versions = [version for version, model in INPUT_FILE_MODELS.items() if type(value) is model]
        if not versions:
            raise ValueError('input_file must be an instance of tRIBSInput')
        j = value.model_dump_json()
        self.set_attribute('input_file', j)
        self.set_attribute('tribs_version', versions[0])

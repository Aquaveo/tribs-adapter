"""Where a file card's file is: its path in the model folder and, once stored, its dataset. Used by the tRIBS 6 and
the tRIBS 5.x input file models alike, so a value can be moved between them."""
from typing import Any

from pydantic import UUID4, BaseModel, model_validator

# tRIBS 6 input files write this word for a value that is not set (e.g. "RESTARTINTRVL" followed by "None").
NOT_SET = 'None'


class FileDatabasePath(BaseModel):
    resource_id: UUID4 | list[UUID4] | None = None
    file_collection_id: UUID4 | list[UUID4] | None = None
    file_collection_paths: list[str] | list[list[str]] = list()
    path: str = ""

    def __setattr__(self, name, value):
        """The word None is an empty path, also when the path is assigned after the model is made."""
        super().__setattr__(name, '' if name == 'path' and value == NOT_SET else value)

    @model_validator(mode='before')
    def validate_model(cls, data: str | dict[str, Any]):
        if isinstance(data, str):
            data = '' if data == NOT_SET else data
            return {
                "resource_id": None,
                "file_collection_id": None,
                "file_collection_paths": list(),
                "path": data,
            }
        elif isinstance(data, dict):
            # Set empty string values for IDs to None
            if data.get('resource_id', "") == "":
                data['resource_id'] = None
            if data.get('file_collection_id', "") == "":
                data['file_collection_id'] = None
            if data.get('path') == NOT_SET:
                data['path'] = ''
            return data
        raise TypeError(f'Expected str or dict, got "{type(data).__name__}" instead.')


class FileDatabasePathCollection(BaseModel):
    file_database_paths: list[FileDatabasePath] = list()
    path: str = ""

    def __setattr__(self, name, value):
        """The word None is an empty path, also when the path is assigned after the model is made."""
        super().__setattr__(name, '' if name == 'path' and value == NOT_SET else value)

    @model_validator(mode='before')
    def validate_model(cls, data: str | dict[str, Any]):
        if isinstance(data, str):
            return {
                "file_database_paths": list(),
                "path": '' if data == NOT_SET else data,
            }
        elif isinstance(data, dict):
            if data.get('path') == NOT_SET:
                data['path'] = ''
            return data
        raise TypeError(f'Expected str or dict, got "{type(data).__name__}" instead.')

"""Read the error code botocore puts on a ClientError."""

from botocore.exceptions import ClientError
from pydantic import BaseModel, Field

# What a refusal whose response names no code reads as.
UNKNOWN_AWS_ERROR_CODE = "unknown"


class _AwsErrorDetail(BaseModel):
    code: str = Field(default=UNKNOWN_AWS_ERROR_CODE, alias="Code")


class _AwsErrorResponse(BaseModel):
    """The part of a botocore ClientError response that names the AWS error."""

    error: _AwsErrorDetail = Field(default_factory=_AwsErrorDetail, alias="Error")


def aws_error_code(error: ClientError) -> str:
    """Return the code AWS refused a call with, UNKNOWN_AWS_ERROR_CODE when it named none."""
    return _AwsErrorResponse.model_validate(error.response).error.code

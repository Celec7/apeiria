"""Ship ordinary native plugins that can be selected like external modules."""

from apeiria.app_dependencies import (
    APP_DEPENDENCIES as APP_DEPENDENCIES,
)
from apeiria.app_dependencies import (
    BUILTINS as BUILTINS,
)
from apeiria.app_dependencies import (
    protects_application_dependency as protects_application_dependency,
)

__all__ = ["APP_DEPENDENCIES", "BUILTINS", "protects_application_dependency"]

"""Callables SDK: mark functions with @deploy and push the repo; the platform does the rest."""
from callables.connections import Ask, Connection, Secret
from callables.decorator import DeployedFunction, Group, Next, command, deploy, registry
from callables.files import File, accept, save_file
from callables.reporting import alert, progress

__version__ = "0.7.0"
__all__ = ["deploy", "command", "Group", "Next", "Connection", "Secret", "Ask", "DeployedFunction", "registry", "File", "accept", "save_file", "progress", "alert", "__version__"]

from . import controllers
from . import models
from . import wizard


def uninstall_hook(env):
    # The deletion triggers write into a table that uninstall removes, so drop them first.
    env['incipient.powerbi.deletion.log']._drop_triggers()

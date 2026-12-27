"""The six system tools, added to the server only when it is started with --system. docs/DESKTOP.md.

They act on the user's own session and machine, as the user, never as administrator. system_run.py starts the programs,
system_guard.py knows what is never stopped, system_mask.py hides secrets in what is read.
"""
from .system_processes import processes
from .system_services import check_services, journal, services
from .system_settings import check_settings, settings
from .system_sound import audio, check_audio, check_notify, notify

# what a tool refuses by its arguments alone, before it looks at the machine: also for the check of a workflow file
CHECKS = {"sys_notify": check_notify, "sys_audio": check_audio, "sys_services": check_services,
          "sys_settings": check_settings}


def register(tool):
    """`tool` is the server's decorator that adds hints and provenance keys."""
    @tool("Show a notification", consequential=True)
    def sys_notify(title: str, body: str = "", urgency: str = "normal"):
        """Show the user a desktop notification; returns its `id`. urgency: low, normal or critical."""
        return notify(title, body, urgency)

    @tool("Sound outputs and inputs", repeatable=True, consequential=True)
    def sys_audio(action: str = "status", target: str = "", value: str = ""):
        """The user's sound outputs and inputs. action: status, volume (value 0-100), mute (value on/off), or default
        (make target the default). target: id or name from status, or output/input for the default one."""
        return audio(action, target, value)

    @tool("Services", consequential=True)
    def sys_services(action: str = "list", unit: str = "", scope: str = "user"):
        """systemd units. action: list (unit filters by part of a name), status, start, stop or restart. scope: user, or
        system (read only). What carries the desktop session is never stopped."""
        return services(action, unit, scope)

    @tool("The user's processes", consequential=True)
    def sys_processes(name: str = "", sort: str = "cpu", limit: int = 20, end: str = ""):
        """The user's processes, a line each: pid:start, name, cpu, memory, command. name filters; sort: cpu, memory.
        end="<pid>:<start>" sends SIGTERM to exactly that process instead."""
        return processes(name, sort, limit, end)

    @tool("Read the journal", reads=True)
    def sys_journal(unit: str = "", since: str = "1h", priority: str = "", text: str = "", lines: int = 50,
                    scope: str = "user"):
        """Lines of the systemd journal, newest last. since: 30m, 2h, 1d or a date. priority: this level and worse (err,
        warning, ...). text: part of the message. scope: user or system."""
        return journal(unit, since, priority, text, lines, scope)

    @tool("GNOME settings", repeatable=True, consequential=True)
    def sys_settings(action: str, schema: str, key: str = "", value: str = ""):
        """GNOME settings (gsettings). action: list (keys and values of a schema), get or set. set checks the value
        first and returns `old`, to put it back. Keys that lock the machine or start programs cannot be set."""
        return settings(action, schema, key, value)

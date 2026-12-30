// The shell's side: where the windows are, what is at a point, and placing a window. In a hidden session the watcher
// installs it in the session's own data folder. In the user's own session only the user does, with the command
// `labhand-desktop-real install`; there it answers nobody but a program that has shown the key in the user's private
// folder (Hello), and Super+Ctrl+Escape halts labhand.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const PATH = '/org/labhand/Hidden';
const INTERFACE = `<node><interface name="org.labhand.Hidden">
  <method name="Started"><arg type="b" direction="out"/></method>
  <method name="Hello"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
  <method name="State"><arg type="s" direction="out"/></method>
  <method name="Windows"><arg type="s" direction="out"/></method>
  <method name="At"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="s" direction="out"/></method>
  <method name="Do"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="(iiii)" direction="in"/>
    <arg type="b" direction="out"/></method>
</interface></node>`;
const POPUPS = [Meta.WindowType.DROPDOWN_MENU, Meta.WindowType.POPUP_MENU, Meta.WindowType.TOOLTIP,
    Meta.WindowType.COMBO, Meta.WindowType.DND, Meta.WindowType.OVERRIDE_OTHER];
const DIALOGS = [Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG];

const SIGNATURES = {Started: '(b)', Hello: '(b)', State: '(s)', Windows: '(s)', At: '(s)', Do: '(b)'};
const HALT_KEY = '<Super><Control>Escape';

const idOf = window => window ? `w${window.get_stable_sequence()}` : '';
const box = r => [r.x, r.y, r.width, r.height];

function windows() {                       // the lowest first
    return global.get_window_actors().map(actor => actor.meta_window).filter(window => window);
}

function told(window) {
    const popup = POPUPS.includes(window.window_type);
    return {
        id: idOf(window), cast: `${window.get_id()}`, pid: window.get_pid(), title: window.get_title() ?? '',
        name: window.get_wm_class() ?? '', frame: box(window.get_frame_rect()), buffer: box(window.get_buffer_rect()),
        kind: popup ? 'popup' : DIALOGS.includes(window.window_type) ? 'dialog' : 'window',
        parent: idOf(window.get_transient_for()), focused: global.display.focus_window === window,
        minimized: window.minimized, maximized: window.is_maximized(), fullscreen: window.is_fullscreen(),
        resizable: window.allows_resize(), movable: window.allows_move(),
    };
}

export default class Hidden extends Extension {
    enable() {
        this._key = null;                  // a hidden session has its bus for itself and needs none
        this._known = new Set();
        if (this.uuid !== 'hidden@labhand') {
            this._folder = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'state', 'labhand-desktop-real']);
            GLib.mkdir_with_parents(this._folder, 0o700);
            this._key = this._newKey();
            this._grabHaltKey();
        }
        const answers = {};
        for (const name in SIGNATURES)
            answers[`${name}Async`] = (args, invocation) => this._answer(name, args, invocation);
        this._object = Gio.DBusExportedObject.wrapJSObject(INTERFACE, answers);
        this._object.export(Gio.DBus.session, PATH);
    }

    disable() {
        this._object?.unexport();
        this._object = null;
        if (this._action)
            global.display.ungrab_accelerator(this._action);
        if (this._activated)
            global.display.disconnect(this._activated);
        this._action = this._activated = null;
        if (this._key)
            GLib.unlink(`${this._folder}/key`);
        this._key = this._known = null;
    }

    _newKey() {
        const stream = Gio.File.new_for_path('/dev/urandom').read(null);
        const key = GLib.compute_checksum_for_bytes(GLib.ChecksumType.SHA256, stream.read_bytes(32, null));
        stream.close(null);
        GLib.file_set_contents_full(`${this._folder}/key`, key, GLib.FileSetContentsFlags.CONSISTENT, 0o600);
        return key;
    }

    _grabHaltKey() {
        this._action = global.display.grab_accelerator(HALT_KEY, Meta.KeyBindingFlags.NONE);
        if (this._action === Meta.KeyBindingAction.NONE) {
            this._action = null;
            return;
        }
        Main.wm.allowKeybinding(Meta.external_binding_name_for_action(this._action), Shell.ActionMode.ALL);
        this._activated = global.display.connect('accelerator-activated', (_display, action) => {
            if (action !== this._action)
                return;
            GLib.mkdir_with_parents(this._folder, 0o700);     // `remove` deletes it, and this runs until the next login
            GLib.file_set_contents(`${this._folder}/halt`, 'the halt key was pressed\n');
            Main.notify('labhand is halted', 'It does nothing on this screen until you run: labhand-desktop-real resume');
        });
    }

    // Without the key a program on the bus learns nothing and moves nothing.
    _answer(name, args, invocation) {
        const sender = invocation.get_sender();
        if (name === 'Hello' && args[0] === this._key)
            this._known.add(sender);
        if (this._key && name !== 'Started' && !this._known.has(sender)) {
            invocation.return_dbus_error('org.labhand.Error.Refused', 'only labhand may ask');
            return;
        }
        try {
            const value = name === 'Hello' ? true : this[name](...args);
            invocation.return_value(new GLib.Variant(SIGNATURES[name], [value]));
        } catch (e) {
            invocation.return_dbus_error('org.labhand.Error.Failed', `${e}`);
        }
    }

    // Whether the desktop itself has the keyboard: the lock screen, a dialog for a password, a menu, the overview.
    State() {
        return JSON.stringify({locked: Main.sessionMode.isLocked, modal: Main.modalCount > 0,
            overview: Main.overview.visible, halt_key: Boolean(this._action),
            focus: idOf(global.display.focus_window)});
    }

    // Until then an invisible pane of the shell lies over everything and takes every click.
    Started() {
        return !Main.layoutManager._startingUp && !Main.overview.visible;
    }

    Windows() {
        return JSON.stringify(windows().map(told));
    }

    // The window that gets a click at this point, or the part of the shell that is above all windows there.
    At(x, y) {
        let actor = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x, y);
        const names = [];
        for (; actor && actor !== global.stage; actor = actor.get_parent()) {
            if (actor instanceof Meta.WindowActor)
                return JSON.stringify({window: idOf(actor.meta_window), title: actor.meta_window.get_title() ?? '',
                    pid: actor.meta_window.get_pid()});       // Windows does not list each, as the desktop's icons
            if (actor.name)
                names.push(actor.name);
            else if (!names.length)
                names.push(actor.constructor.name);
        }
        return JSON.stringify({window: '', title: names.join(' in ') || 'the background'});
    }

    Do(id, action, [x, y, width, height]) {
        const window = windows().find(w => idOf(w) === id);
        if (!window)
            return false;
        const now = global.get_current_time();
        if (action === 'focus')
            window.activate(now);
        else if (action === 'place')
            window.move_resize_frame(true, x, y, width, height);
        else if (action === 'maximize')
            window.maximize();
        else if (action === 'unmaximize')
            window.unmaximize();
        else if (action === 'minimize')
            window.minimize();
        else if (action === 'close')
            window.delete(now);
        else
            return false;
        return true;
    }
}

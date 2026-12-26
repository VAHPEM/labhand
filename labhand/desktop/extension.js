// The shell's side of a hidden session: where the windows are, what is at a point, and placing a window.
// The watcher installs it in the session's own data folder only; the helper asks it over the session's own bus.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const PATH = '/org/labhand/Hidden';
const INTERFACE = `<node><interface name="org.labhand.Hidden">
  <method name="Started"><arg type="b" direction="out"/></method>
  <method name="Windows"><arg type="s" direction="out"/></method>
  <method name="At"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="s" direction="out"/></method>
  <method name="Do"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="(iiii)" direction="in"/>
    <arg type="b" direction="out"/></method>
</interface></node>`;
const POPUPS = [Meta.WindowType.DROPDOWN_MENU, Meta.WindowType.POPUP_MENU, Meta.WindowType.TOOLTIP,
    Meta.WindowType.COMBO, Meta.WindowType.DND, Meta.WindowType.OVERRIDE_OTHER];
const DIALOGS = [Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG];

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
        this._object = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this);
        this._object.export(Gio.DBus.session, PATH);
    }

    disable() {
        this._object?.unexport();
        this._object = null;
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
                return JSON.stringify({window: idOf(actor.meta_window), title: actor.meta_window.get_title() ?? ''});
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

/*
 * libpipa-vte-touch.so — Touchscreen scrolling workaround for GTK4/VTE (Ptyxis).
 *
 * 1) Normal scrollback (GNOME/vte#2964): VTE 0.84 attaches a bubble-phase
 *    GtkGestureClick ("vte-click-gesture") that claims the sequence on press,
 *    forcing parent GtkScrolledWindow's capture-phase kinetic pan gesture to
 *    deny touchscreen swipes. Leaving single-press claims unclaimed for
 *    GDK_SOURCE_TOUCHSCREEN (GDK_TOUCH_BEGIN) lets GtkScrolledWindow claim
 *    vertical drags to scroll while preserving taps, long-press menus, mouse,
 *    touchpad, and stylus selection.
 *
 * 2) Alternate screen / TUI apps (e.g. opencode, less, htop, vim, tmux):
 *    When vadjustment has no scrollback (upper - lower <= page_size),
 *    GtkScrolledWindow refuses to pan and never emits scroll events to VTE.
 *    We attach a touch-only capture-phase GtkGestureDrag on VteTerminal that
 *    stays out of the way when scrollback exists, and when no scrollback
 *    exists translates vertical finger drags into VTE motion + scroll signals
 *    so both mouse-tracking TUIs (SGR wheel) and alt-screen pagers scroll.
 */

#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>

static double pipa_fabs(double v) {
    return v < 0.0 ? -v : v;
}

#define PIPA_VTE_TOUCH_SO "/usr/local/lib/libpipa-vte-touch.so"
#define PIPA_ALT_DRAG_THRESHOLD 10.0
#define PIPA_ALT_PIXELS_PER_NOTCH 20.0

typedef void GtkGesture;
typedef void GtkGestureDrag;
typedef void GtkGestureSingle;
typedef void GtkEventController;
typedef void GtkScrolledWindow;
typedef void GtkAdjustment;
typedef void GtkWidget;
typedef void GdkEvent;
typedef void GdkDevice;

/* Verified from Gtk-4.0.typelib and Gdk-4.0.typelib on Ubuntu 26.04:
 *   GTK_EVENT_SEQUENCE_CLAIMED = 1
 *   GTK_EVENT_SEQUENCE_DENIED  = 2
 *   GTK_PHASE_CAPTURE          = 1
 *   GDK_SOURCE_TOUCHSCREEN     = 3
 *   GDK_TOUCH_BEGIN            = 17
 */
#define PIPA_GTK_EVENT_SEQUENCE_CLAIMED 1
#define PIPA_GTK_EVENT_SEQUENCE_DENIED  2
#define PIPA_GTK_PHASE_CAPTURE          1
#define PIPA_GDK_SOURCE_TOUCHSCREEN     3
#define PIPA_GDK_TOUCH_BEGIN            17

typedef struct {
    GtkWidget *widget;
    GtkEventController *motion_ctrl;
    GtkEventController *scroll_ctrl;
    GtkGesture *drag_gesture;
    double start_x;
    double start_y;
    double last_y;
    int active;
    int claimed;
} PipaVteTouchState;

static int (*real_gtk_gesture_set_state)(GtkGesture *, int) = NULL;
static void (*real_gtk_widget_add_controller)(GtkWidget *, GtkEventController *) = NULL;
static GdkEvent *(*real_gtk_event_controller_get_current_event)(GtkEventController *) = NULL;

static const char *(*p_get_name)(GtkEventController *) = NULL;
static GdkDevice *(*p_event_get_device)(GdkEvent *) = NULL;
static int (*p_event_get_type)(GdkEvent *) = NULL;
static int (*p_device_get_source)(GdkDevice *) = NULL;

static GtkGesture *(*p_gesture_drag_new)(void) = NULL;
static void (*p_gesture_single_set_touch_only)(GtkGestureSingle *, int) = NULL;
static void (*p_ctrl_set_phase)(GtkEventController *, int) = NULL;
static void (*p_ctrl_set_name)(GtkEventController *, const char *) = NULL;
static GtkWidget *(*p_widget_get_ancestor)(GtkWidget *, unsigned long) = NULL;
static unsigned long (*p_sw_get_type)(void) = NULL;
static GtkAdjustment *(*p_sw_get_vadjustment)(GtkScrolledWindow *) = NULL;
static double (*p_adj_get_lower)(GtkAdjustment *) = NULL;
static double (*p_adj_get_upper)(GtkAdjustment *) = NULL;
static double (*p_adj_get_page_size)(GtkAdjustment *) = NULL;

static unsigned long (*p_g_signal_connect_data)(void *, const char *, void *, void *, void *, int) = NULL;
static void (*p_g_signal_emit_by_name)(void *, const char *, ...) = NULL;
static void *(*p_g_object_get_data)(void *, const char *) = NULL;
static void (*p_g_object_set_data_full)(void *, const char *, void *, void (*)(void *)) = NULL;

static GdkEvent *g_synth_event = NULL;

static void strip_self_from_ld_preload(void) {
    const char *preload = getenv("LD_PRELOAD");
    const char *match;
    size_t self_len;
    size_t total;
    char *buf;
    char *out;
    const char *p;

    if (!preload || !*preload)
        return;

    self_len = strlen(PIPA_VTE_TOUCH_SO);
    match = strstr(preload, PIPA_VTE_TOUCH_SO);
    if (!match)
        return;

    if (strcmp(preload, PIPA_VTE_TOUCH_SO) == 0) {
        unsetenv("LD_PRELOAD");
        return;
    }

    total = strlen(preload);
    buf = malloc(total + 1);
    if (!buf)
        return;

    out = buf;
    p = preload;
    while (*p) {
        const char *sep = p;
        size_t tok_len;
        while (*sep && *sep != ':' && *sep != ' ')
            sep++;
        tok_len = (size_t)(sep - p);
        if (tok_len > 0 && !(tok_len == self_len && memcmp(p, PIPA_VTE_TOUCH_SO, self_len) == 0)) {
            if (out != buf)
                *out++ = ':';
            memcpy(out, p, tok_len);
            out += tok_len;
        }
        p = sep;
        while (*p == ':' || *p == ' ')
            p++;
    }
    *out = '\0';

    if (out == buf)
        unsetenv("LD_PRELOAD");
    else
        setenv("LD_PRELOAD", buf, 1);

    free(buf);
}

__attribute__((constructor))
static void init_syms(void) {
    if (real_gtk_gesture_set_state)
        return;

    strip_self_from_ld_preload();
    real_gtk_gesture_set_state = dlsym(RTLD_NEXT, "gtk_gesture_set_state");
    real_gtk_widget_add_controller = dlsym(RTLD_NEXT, "gtk_widget_add_controller");
    real_gtk_event_controller_get_current_event = dlsym(RTLD_NEXT, "gtk_event_controller_get_current_event");

    p_get_name = dlsym(RTLD_DEFAULT, "gtk_event_controller_get_name");
    p_event_get_device = dlsym(RTLD_DEFAULT, "gdk_event_get_device");
    p_event_get_type = dlsym(RTLD_DEFAULT, "gdk_event_get_event_type");
    p_device_get_source = dlsym(RTLD_DEFAULT, "gdk_device_get_source");

    p_gesture_drag_new = dlsym(RTLD_DEFAULT, "gtk_gesture_drag_new");
    p_gesture_single_set_touch_only = dlsym(RTLD_DEFAULT, "gtk_gesture_single_set_touch_only");
    p_ctrl_set_phase = dlsym(RTLD_DEFAULT, "gtk_event_controller_set_propagation_phase");
    p_ctrl_set_name = dlsym(RTLD_DEFAULT, "gtk_event_controller_set_name");
    p_widget_get_ancestor = dlsym(RTLD_DEFAULT, "gtk_widget_get_ancestor");
    p_sw_get_type = dlsym(RTLD_DEFAULT, "gtk_scrolled_window_get_type");
    p_sw_get_vadjustment = dlsym(RTLD_DEFAULT, "gtk_scrolled_window_get_vadjustment");
    p_adj_get_lower = dlsym(RTLD_DEFAULT, "gtk_adjustment_get_lower");
    p_adj_get_upper = dlsym(RTLD_DEFAULT, "gtk_adjustment_get_upper");
    p_adj_get_page_size = dlsym(RTLD_DEFAULT, "gtk_adjustment_get_page_size");

    p_g_signal_connect_data = dlsym(RTLD_DEFAULT, "g_signal_connect_data");
    p_g_signal_emit_by_name = dlsym(RTLD_DEFAULT, "g_signal_emit_by_name");
    p_g_object_get_data = dlsym(RTLD_DEFAULT, "g_object_get_data");
    p_g_object_set_data_full = dlsym(RTLD_DEFAULT, "g_object_set_data_full");
}

static PipaVteTouchState *get_or_create_state(GtkWidget *widget) {
    PipaVteTouchState *st;
    if (!widget || !p_g_object_get_data || !p_g_object_set_data_full)
        return NULL;
    st = (PipaVteTouchState *)p_g_object_get_data(widget, "pipa-vte-touch-state");
    if (!st) {
        st = calloc(1, sizeof(PipaVteTouchState));
        if (!st)
            return NULL;
        st->widget = widget;
        p_g_object_set_data_full(widget, "pipa-vte-touch-state", st, free);
    }
    return st;
}

static int widget_has_scrollback(GtkWidget *widget) {
    GtkScrolledWindow *sw;
    GtkAdjustment *adj;
    double lower, upper, page_size;

    if (!widget || !p_widget_get_ancestor || !p_sw_get_type || !p_sw_get_vadjustment ||
        !p_adj_get_lower || !p_adj_get_upper || !p_adj_get_page_size)
        return 1;

    sw = p_widget_get_ancestor(widget, p_sw_get_type());
    if (!sw)
        return 0;
    adj = p_sw_get_vadjustment(sw);
    if (!adj)
        return 0;

    lower = p_adj_get_lower(adj);
    upper = p_adj_get_upper(adj);
    page_size = p_adj_get_page_size(adj);
    return (upper - lower) > (page_size + 0.5);
}

static void on_alt_drag_begin(GtkGestureDrag *gesture, double start_x, double start_y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    st->active = 0;
    st->claimed = 0;
    st->start_x = start_x;
    st->start_y = start_y;
    st->last_y = 0.0;

    if (!st->scroll_ctrl || widget_has_scrollback(st->widget)) {
        real_gtk_gesture_set_state((GtkGesture *)gesture, PIPA_GTK_EVENT_SEQUENCE_DENIED);
        return;
    }

    st->active = 1;
}

static void on_alt_drag_update(GtkGestureDrag *gesture, double offset_x, double offset_y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    GdkEvent *ev;
    double delta_px;
    double dy;
    int handled = 0;

    if (!st->active || !st->scroll_ctrl || !p_g_signal_emit_by_name)
        return;

    if (!st->claimed) {
        if (pipa_fabs(offset_y) < PIPA_ALT_DRAG_THRESHOLD)
            return;
        if (pipa_fabs(offset_x) > pipa_fabs(offset_y) * 1.2) {
            st->active = 0;
            real_gtk_gesture_set_state((GtkGesture *)gesture, PIPA_GTK_EVENT_SEQUENCE_DENIED);
            return;
        }
        st->claimed = 1;
        real_gtk_gesture_set_state((GtkGesture *)gesture, PIPA_GTK_EVENT_SEQUENCE_CLAIMED);

        ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);
        if (ev && st->motion_ctrl) {
            g_synth_event = ev;
            p_g_signal_emit_by_name(st->motion_ctrl, "motion", st->start_x, st->start_y);
            g_synth_event = NULL;
        }
    }

    delta_px = offset_y - st->last_y;
    st->last_y = offset_y;
    if (delta_px == 0.0)
        return;

    dy = -delta_px / PIPA_ALT_PIXELS_PER_NOTCH;
    ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);
    if (!ev)
        return;

    g_synth_event = ev;
    p_g_signal_emit_by_name(st->scroll_ctrl, "scroll", 0.0, dy, &handled);
    g_synth_event = NULL;
}

static void on_alt_drag_end(GtkGestureDrag *gesture, double offset_x, double offset_y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    (void)gesture;
    (void)offset_x;
    (void)offset_y;
    st->active = 0;
    st->claimed = 0;
    st->last_y = 0.0;
}

GdkEvent *gtk_event_controller_get_current_event(GtkEventController *controller) {
    if (!real_gtk_event_controller_get_current_event)
        init_syms();
    if (g_synth_event)
        return g_synth_event;
    return real_gtk_event_controller_get_current_event(controller);
}

void gtk_widget_add_controller(GtkWidget *widget, GtkEventController *controller) {
    const char *name;
    PipaVteTouchState *st;

    if (!real_gtk_widget_add_controller)
        init_syms();

    real_gtk_widget_add_controller(widget, controller);

    if (!widget || !controller || !p_get_name)
        return;
    name = p_get_name(controller);
    if (!name)
        return;

    if (strcmp(name, "vte-motion-controller") == 0) {
        st = get_or_create_state(widget);
        if (st)
            st->motion_ctrl = controller;
    } else if (strcmp(name, "vte-scroll-controller") == 0) {
        st = get_or_create_state(widget);
        if (st)
            st->scroll_ctrl = controller;
    } else if (strcmp(name, "vte-click-gesture") == 0 &&
               p_gesture_drag_new && p_gesture_single_set_touch_only &&
               p_ctrl_set_phase && p_ctrl_set_name && p_g_signal_connect_data) {
        st = get_or_create_state(widget);
        if (st && !st->drag_gesture) {
            GtkGesture *drag = p_gesture_drag_new();
            st->drag_gesture = drag;
            p_gesture_single_set_touch_only((GtkGestureSingle *)drag, 1);
            p_ctrl_set_phase((GtkEventController *)drag, PIPA_GTK_PHASE_CAPTURE);
            p_ctrl_set_name((GtkEventController *)drag, "pipa-vte-touch-drag");
            p_g_signal_connect_data(drag, "drag-begin", (void *)on_alt_drag_begin, st, NULL, 0);
            p_g_signal_connect_data(drag, "drag-update", (void *)on_alt_drag_update, st, NULL, 0);
            p_g_signal_connect_data(drag, "drag-end", (void *)on_alt_drag_end, st, NULL, 0);
            real_gtk_widget_add_controller(widget, (GtkEventController *)drag);
        }
    }
}

int gtk_gesture_set_state(GtkGesture *gesture, int state) {
    if (!real_gtk_gesture_set_state)
        init_syms();

    if (state == PIPA_GTK_EVENT_SEQUENCE_CLAIMED &&
        p_get_name && real_gtk_event_controller_get_current_event &&
        p_event_get_device && p_event_get_type && p_device_get_source) {
        const char *name = p_get_name((GtkEventController *)gesture);
        if (name && strcmp(name, "vte-click-gesture") == 0) {
            GdkEvent *ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);
            if (ev && p_event_get_type(ev) == PIPA_GDK_TOUCH_BEGIN) {
                GdkDevice *dev = p_event_get_device(ev);
                if (dev && p_device_get_source(dev) == PIPA_GDK_SOURCE_TOUCHSCREEN)
                    return 1;
            }
        }
    }

    return real_gtk_gesture_set_state(gesture, state);
}

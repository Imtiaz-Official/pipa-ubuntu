/*
 * libpipa-vte-touch.so — Touchscreen scroll & long-press selection for GTK4/VTE (Ptyxis).
 *
 * 1) Normal scrollback (GNOME/vte#2964): Leaving single-press claims unclaimed
 *    on "vte-click-gesture" for GDK_SOURCE_TOUCHSCREEN (GDK_TOUCH_BEGIN) lets
 *    parent GtkScrolledWindow claim quick vertical swipes for kinetic scrolling.
 *
 * 2) Alternate screen / TUI apps (e.g. opencode, less, htop, vim, tmux):
 *    When vadjustment has no scrollback (upper - lower <= page_size), a
 *    capture-phase touch GtkGestureDrag translates vertical swipes into VTE
 *    motion + scroll signals (SGR mouse wheel or alt-screen Up/Down keys).
 *
 * 3) Long-press drag selection & context menu:
 *    Suppresses VTE's automatic bubble long-press popup at 500 ms and runs a
 *    capture-phase touch GtkGestureLongPress (delay_factor 0.75 = ~375 ms)
 *    grouped with the capture GtkGestureDrag:
 *      - Moving before ~375 ms cancels long-press and scrolls normally.
 *      - Holding ~375 ms claims the gesture (locking out scrolling):
 *          * Dragging highlights text via VTE motion events, finalizes the
 *            selection on release, and opens the Copy/Paste context menu.
 *          * Lifting without dragging (or holding still to 850 ms) opens the
 *            touch context menu (Copy / Paste / Select All) immediately.
 */

#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>

#define PIPA_VTE_TOUCH_SO "/usr/local/lib/libpipa-vte-touch.so"
#define PIPA_ALT_DRAG_THRESHOLD 10.0
#define PIPA_ALT_PIXELS_PER_NOTCH 20.0
#define PIPA_LONG_PRESS_DELAY_FACTOR 0.75
#define PIPA_LONG_PRESS_MENU_TIMEOUT_MS 475

typedef void GtkGesture;
typedef void GtkGestureDrag;
typedef void GtkGestureSingle;
typedef void GtkGestureLongPress;
typedef void GtkEventController;
typedef void GtkScrolledWindow;
typedef void GtkAdjustment;
typedef void GtkWidget;
typedef void GdkEvent;
typedef void GdkEventSequence;
typedef void GdkDevice;

/* Verified from Gtk-4.0.typelib and Gdk-4.0.typelib on Ubuntu 26.04:
 *   GTK_PHASE_NONE             = 0
 *   GTK_PHASE_CAPTURE          = 1
 *   GTK_EVENT_SEQUENCE_CLAIMED = 1
 *   GTK_EVENT_SEQUENCE_DENIED  = 2
 *   GDK_SHIFT_MASK             = 1
 *   GDK_SOURCE_TOUCHSCREEN     = 3
 *   GDK_TOUCH_BEGIN            = 17
 */
#define PIPA_GTK_PHASE_NONE             0
#define PIPA_GTK_PHASE_CAPTURE          1
#define PIPA_GTK_EVENT_SEQUENCE_CLAIMED 1
#define PIPA_GTK_EVENT_SEQUENCE_DENIED  2
#define PIPA_GDK_SHIFT_MASK             1
#define PIPA_GDK_SOURCE_TOUCHSCREEN     3
#define PIPA_GDK_TOUCH_BEGIN            17

static double pipa_fabs(double v) {
    return v < 0.0 ? -v : v;
}

typedef struct {
    GtkWidget *widget;
    GtkEventController *motion_ctrl;
    GtkEventController *scroll_ctrl;
    GtkEventController *long_press_ctrl;
    GtkGesture *click_gesture;
    GtkGesture *drag_gesture;
    GtkGesture *long_press_cap;
    double start_x;
    double start_y;
    double cur_x;
    double cur_y;
    double last_scroll_y;
    unsigned int menu_timer_id;
    int has_scrollback;
    int alt_scroll_active;
    int alt_scroll_claimed;
    int select_armed;
    int selecting;
    int menu_shown;
} PipaVteTouchState;

static int (*real_gtk_gesture_set_state)(GtkGesture *, int) = NULL;
static void (*real_gtk_widget_add_controller)(GtkWidget *, GtkEventController *) = NULL;
static GdkEvent *(*real_gtk_event_controller_get_current_event)(GtkEventController *) = NULL;
static int (*real_gtk_gesture_handles_sequence)(GtkGesture *, GdkEventSequence *) = NULL;
static GdkEvent *(*real_gtk_gesture_get_last_event)(GtkGesture *, GdkEventSequence *) = NULL;
static unsigned int (*real_gtk_gesture_single_get_current_button)(GtkGestureSingle *) = NULL;
static unsigned int (*real_gdk_event_get_modifier_state)(GdkEvent *) = NULL;

static const char *(*p_get_name)(GtkEventController *) = NULL;
static GdkDevice *(*p_event_get_device)(GdkEvent *) = NULL;
static int (*p_event_get_type)(GdkEvent *) = NULL;
static int (*p_device_get_source)(GdkDevice *) = NULL;

static GtkGesture *(*p_gesture_drag_new)(void) = NULL;
static GtkGesture *(*p_gesture_long_press_new)(void) = NULL;
static void (*p_gesture_long_press_set_delay_factor)(GtkGestureLongPress *, double) = NULL;
static void (*p_gesture_group)(GtkGesture *, GtkGesture *) = NULL;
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
static unsigned int (*p_g_timeout_add)(unsigned int, int (*)(void *), void *) = NULL;
static int (*p_g_source_remove)(unsigned int) = NULL;

static GdkEvent *g_synth_event = NULL;
static GtkGesture *g_synth_click_gesture = NULL;
static int g_force_shift_mod = 0;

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
    real_gtk_gesture_handles_sequence = dlsym(RTLD_NEXT, "gtk_gesture_handles_sequence");
    real_gtk_gesture_get_last_event = dlsym(RTLD_NEXT, "gtk_gesture_get_last_event");
    real_gtk_gesture_single_get_current_button = dlsym(RTLD_NEXT, "gtk_gesture_single_get_current_button");
    real_gdk_event_get_modifier_state = dlsym(RTLD_NEXT, "gdk_event_get_modifier_state");

    p_get_name = dlsym(RTLD_DEFAULT, "gtk_event_controller_get_name");
    p_event_get_device = dlsym(RTLD_DEFAULT, "gdk_event_get_device");
    p_event_get_type = dlsym(RTLD_DEFAULT, "gdk_event_get_event_type");
    p_device_get_source = dlsym(RTLD_DEFAULT, "gdk_device_get_source");

    p_gesture_drag_new = dlsym(RTLD_DEFAULT, "gtk_gesture_drag_new");
    p_gesture_long_press_new = dlsym(RTLD_DEFAULT, "gtk_gesture_long_press_new");
    p_gesture_long_press_set_delay_factor = dlsym(RTLD_DEFAULT, "gtk_gesture_long_press_set_delay_factor");
    p_gesture_group = dlsym(RTLD_DEFAULT, "gtk_gesture_group");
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
    p_g_timeout_add = dlsym(RTLD_DEFAULT, "g_timeout_add");
    p_g_source_remove = dlsym(RTLD_DEFAULT, "g_source_remove");
}

static void cancel_menu_timer(PipaVteTouchState *st) {
    if (st->menu_timer_id && p_g_source_remove) {
        p_g_source_remove(st->menu_timer_id);
        st->menu_timer_id = 0;
    }
}

static void free_state(void *data) {
    PipaVteTouchState *st = (PipaVteTouchState *)data;
    if (st) {
        cancel_menu_timer(st);
        free(st);
    }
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
        p_g_object_set_data_full(widget, "pipa-vte-touch-state", st, free_state);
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

static void open_vte_context_menu(PipaVteTouchState *st, double x, double y) {
    if (!st->long_press_ctrl || !p_g_signal_emit_by_name || st->menu_shown)
        return;
    st->menu_shown = 1;
    p_g_signal_emit_by_name(st->long_press_ctrl, "pressed", x, y);
}

static int on_stationary_menu_timeout(void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    st->menu_timer_id = 0;
    if (st->select_armed && !st->selecting && !st->menu_shown) {
        st->select_armed = 0;
        open_vte_context_menu(st, st->cur_x, st->cur_y);
    }
    return 0;
}

static void on_touch_drag_begin(GtkGestureDrag *gesture, double start_x, double start_y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    (void)gesture;

    cancel_menu_timer(st);
    st->start_x = start_x;
    st->start_y = start_y;
    st->cur_x = start_x;
    st->cur_y = start_y;
    st->last_scroll_y = 0.0;
    st->select_armed = 0;
    st->selecting = 0;
    st->menu_shown = 0;
    st->has_scrollback = widget_has_scrollback(st->widget);
    st->alt_scroll_active = (!st->has_scrollback && st->scroll_ctrl != NULL);
    st->alt_scroll_claimed = 0;
}

static void on_long_press_cap_pressed(GtkGestureLongPress *gesture, double x, double y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;

    st->select_armed = 1;
    st->selecting = 0;
    st->alt_scroll_active = 0;
    st->alt_scroll_claimed = 0;
    st->cur_x = x;
    st->cur_y = y;

    /* Claiming long_press_cap also claims grouped drag_gesture in CAPTURE phase,
     * cancelling parent GtkScrolledWindow panning and bubble click-gesture. */
    real_gtk_gesture_set_state((GtkGesture *)gesture, PIPA_GTK_EVENT_SEQUENCE_CLAIMED);

    /* If user keeps holding without dragging, pop up context menu automatically. */
    cancel_menu_timer(st);
    if (p_g_timeout_add)
        st->menu_timer_id = p_g_timeout_add(PIPA_LONG_PRESS_MENU_TIMEOUT_MS, on_stationary_menu_timeout, st);
}

static void on_touch_drag_update(GtkGestureDrag *gesture, double offset_x, double offset_y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    GdkEvent *ev;

    st->cur_x = st->start_x + offset_x;
    st->cur_y = st->start_y + offset_y;

    /* Mode 1: Long-press selection drag */
    if (st->select_armed) {
        if (!st->selecting && (offset_x * offset_x + offset_y * offset_y) >= 16.0) {
            st->selecting = 1;
            cancel_menu_timer(st);
            /* In mouse-tracking TUI apps, initial press didn't arm selection;
             * re-arm selection via Shift+press right as drag-selection begins. */
            if (!st->has_scrollback && st->click_gesture && p_g_signal_emit_by_name) {
                ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);
                if (ev) {
                    g_synth_click_gesture = st->click_gesture;
                    g_synth_event = ev;
                    g_force_shift_mod = 1;
                    p_g_signal_emit_by_name(st->click_gesture, "pressed", 1, st->start_x, st->start_y);
                    g_force_shift_mod = 0;
                    g_synth_event = NULL;
                    g_synth_click_gesture = NULL;
                }
            }
        }
        if (st->selecting && st->motion_ctrl && p_g_signal_emit_by_name) {
            ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);
            if (ev) {
                g_synth_event = ev;
                p_g_signal_emit_by_name(st->motion_ctrl, "motion", st->cur_x, st->cur_y);
                g_synth_event = NULL;
            }
        }
        return;
    }

    /* Mode 2: Alternate-screen / TUI touch scroll */
    if (!st->alt_scroll_active || !st->scroll_ctrl || !p_g_signal_emit_by_name)
        return;

    if (!st->alt_scroll_claimed) {
        if (pipa_fabs(offset_y) < PIPA_ALT_DRAG_THRESHOLD)
            return;
        if (pipa_fabs(offset_x) > pipa_fabs(offset_y) * 1.2) {
            st->alt_scroll_active = 0;
            real_gtk_gesture_set_state((GtkGesture *)gesture, PIPA_GTK_EVENT_SEQUENCE_DENIED);
            return;
        }
        st->alt_scroll_claimed = 1;
        real_gtk_gesture_set_state((GtkGesture *)gesture, PIPA_GTK_EVENT_SEQUENCE_CLAIMED);

        ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);
        if (ev && st->motion_ctrl) {
            g_synth_event = ev;
            p_g_signal_emit_by_name(st->motion_ctrl, "motion", st->start_x, st->start_y);
            g_synth_event = NULL;
        }
    }

    {
        double delta_px = offset_y - st->last_scroll_y;
        double dy;
        int handled = 0;

        st->last_scroll_y = offset_y;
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
}

static void on_touch_drag_end(GtkGestureDrag *gesture, double offset_x, double offset_y, void *user_data) {
    PipaVteTouchState *st = (PipaVteTouchState *)user_data;
    GdkEvent *ev = real_gtk_event_controller_get_current_event((GtkEventController *)gesture);

    cancel_menu_timer(st);
    st->cur_x = st->start_x + offset_x;
    st->cur_y = st->start_y + offset_y;

    if (st->selecting) {
        if (ev && st->click_gesture && p_g_signal_emit_by_name) {
            g_synth_click_gesture = st->click_gesture;
            g_synth_event = ev;
            p_g_signal_emit_by_name(st->click_gesture, "released", 1, st->cur_x, st->cur_y);
            g_synth_event = NULL;
            g_synth_click_gesture = NULL;
        }
        open_vte_context_menu(st, st->cur_x, st->cur_y);
    } else if (st->select_armed && !st->menu_shown) {
        open_vte_context_menu(st, st->cur_x, st->cur_y);
    }

    st->alt_scroll_active = 0;
    st->alt_scroll_claimed = 0;
    st->select_armed = 0;
    st->selecting = 0;
    st->menu_shown = 0;
    st->last_scroll_y = 0.0;
}

GdkEvent *gtk_event_controller_get_current_event(GtkEventController *controller) {
    if (!real_gtk_event_controller_get_current_event)
        init_syms();
    if (g_synth_event)
        return g_synth_event;
    return real_gtk_event_controller_get_current_event(controller);
}

int gtk_gesture_handles_sequence(GtkGesture *gesture, GdkEventSequence *sequence) {
    if (!real_gtk_gesture_handles_sequence)
        init_syms();
    if (g_synth_click_gesture && gesture == g_synth_click_gesture)
        return 1;
    return real_gtk_gesture_handles_sequence(gesture, sequence);
}

GdkEvent *gtk_gesture_get_last_event(GtkGesture *gesture, GdkEventSequence *sequence) {
    if (!real_gtk_gesture_get_last_event)
        init_syms();
    if (g_synth_click_gesture && gesture == g_synth_click_gesture && g_synth_event)
        return g_synth_event;
    return real_gtk_gesture_get_last_event(gesture, sequence);
}

unsigned int gtk_gesture_single_get_current_button(GtkGestureSingle *gesture) {
    if (!real_gtk_gesture_single_get_current_button)
        init_syms();
    if (g_synth_click_gesture && (GtkGesture *)gesture == g_synth_click_gesture)
        return 1;
    return real_gtk_gesture_single_get_current_button(gesture);
}

unsigned int gdk_event_get_modifier_state(GdkEvent *event) {
    unsigned int state;
    if (!real_gdk_event_get_modifier_state)
        init_syms();
    state = real_gdk_event_get_modifier_state(event);
    if (g_force_shift_mod)
        state |= PIPA_GDK_SHIFT_MASK;
    return state;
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
    } else if (strcmp(name, "vte-long-press-gesture") == 0) {
        st = get_or_create_state(widget);
        if (st) {
            st->long_press_ctrl = controller;
            if (p_ctrl_set_phase)
                p_ctrl_set_phase(controller, PIPA_GTK_PHASE_NONE);
        }
    } else if (strcmp(name, "vte-click-gesture") == 0 &&
               p_gesture_drag_new && p_gesture_long_press_new &&
               p_gesture_group && p_gesture_single_set_touch_only &&
               p_ctrl_set_phase && p_ctrl_set_name && p_g_signal_connect_data) {
        st = get_or_create_state(widget);
        if (st)
            st->click_gesture = (GtkGesture *)controller;
        if (st && !st->drag_gesture) {
            GtkGesture *drag = p_gesture_drag_new();
            GtkGesture *lp = p_gesture_long_press_new();

            st->drag_gesture = drag;
            st->long_press_cap = lp;

            p_gesture_single_set_touch_only((GtkGestureSingle *)drag, 1);
            p_ctrl_set_phase((GtkEventController *)drag, PIPA_GTK_PHASE_CAPTURE);
            p_ctrl_set_name((GtkEventController *)drag, "pipa-vte-touch-drag");
            p_g_signal_connect_data(drag, "drag-begin", (void *)on_touch_drag_begin, st, NULL, 0);
            p_g_signal_connect_data(drag, "drag-update", (void *)on_touch_drag_update, st, NULL, 0);
            p_g_signal_connect_data(drag, "drag-end", (void *)on_touch_drag_end, st, NULL, 0);

            p_gesture_single_set_touch_only((GtkGestureSingle *)lp, 1);
            if (p_gesture_long_press_set_delay_factor)
                p_gesture_long_press_set_delay_factor((GtkGestureLongPress *)lp, PIPA_LONG_PRESS_DELAY_FACTOR);
            p_ctrl_set_phase((GtkEventController *)lp, PIPA_GTK_PHASE_CAPTURE);
            p_ctrl_set_name((GtkEventController *)lp, "pipa-vte-long-press");
            p_g_signal_connect_data(lp, "pressed", (void *)on_long_press_cap_pressed, st, NULL, 0);

            p_gesture_group(lp, drag);
            real_gtk_widget_add_controller(widget, (GtkEventController *)drag);
            real_gtk_widget_add_controller(widget, (GtkEventController *)lp);
        }
    }
}

int gtk_gesture_set_state(GtkGesture *gesture, int state) {
    if (!real_gtk_gesture_set_state)
        init_syms();

    if (g_synth_click_gesture && gesture == g_synth_click_gesture)
        return 1;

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

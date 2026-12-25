/*
 * libpipa-vte-touch.so — LD_PRELOAD workaround for GNOME/vte#2964 on GTK4.
 *
 * VTE 0.84 attaches a bubble-phase GtkGestureClick ("vte-click-gesture") that
 * claims the event sequence unconditionally on press so text selection works,
 * which forces parent GtkScrolledWindow's capture-phase kinetic pan/drag
 * gesture to deny touchscreen swipes. Leaving single-press claims unclaimed
 * for GDK_SOURCE_TOUCHSCREEN (GDK_TOUCH_BEGIN) lets GtkScrolledWindow claim
 * vertical drags to scroll while preserving taps, long-press menus, mouse,
 * touchpad, and stylus selection.
 */

#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>

#define PIPA_VTE_TOUCH_SO "/usr/local/lib/libpipa-vte-touch.so"

typedef void GtkGesture;
typedef void GtkEventController;
typedef void GdkEvent;
typedef void GdkDevice;

/* Verified from Gtk-4.0.typelib and Gdk-4.0.typelib on Ubuntu 26.04:
 *   GTK_EVENT_SEQUENCE_CLAIMED = 1
 *   GDK_SOURCE_TOUCHSCREEN     = 3
 *   GDK_TOUCH_BEGIN            = 17
 */
#define PIPA_GTK_EVENT_SEQUENCE_CLAIMED 1
#define PIPA_GDK_SOURCE_TOUCHSCREEN     3
#define PIPA_GDK_TOUCH_BEGIN            17

static int (*real_gtk_gesture_set_state)(GtkGesture *, int) = NULL;
static const char *(*p_get_name)(GtkEventController *) = NULL;
static GdkEvent *(*p_get_current_event)(GtkEventController *) = NULL;
static GdkDevice *(*p_event_get_device)(GdkEvent *) = NULL;
static int (*p_event_get_type)(GdkEvent *) = NULL;
static int (*p_device_get_source)(GdkDevice *) = NULL;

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
    strip_self_from_ld_preload();
    real_gtk_gesture_set_state = dlsym(RTLD_NEXT, "gtk_gesture_set_state");
    p_get_name = dlsym(RTLD_DEFAULT, "gtk_event_controller_get_name");
    p_get_current_event = dlsym(RTLD_DEFAULT, "gtk_event_controller_get_current_event");
    p_event_get_device = dlsym(RTLD_DEFAULT, "gdk_event_get_device");
    p_event_get_type = dlsym(RTLD_DEFAULT, "gdk_event_get_event_type");
    p_device_get_source = dlsym(RTLD_DEFAULT, "gdk_device_get_source");
}

int gtk_gesture_set_state(GtkGesture *gesture, int state) {
    if (!real_gtk_gesture_set_state)
        init_syms();

    if (state == PIPA_GTK_EVENT_SEQUENCE_CLAIMED &&
        p_get_name && p_get_current_event &&
        p_event_get_device && p_event_get_type && p_device_get_source) {
        const char *name = p_get_name((GtkEventController *)gesture);
        if (name && strcmp(name, "vte-click-gesture") == 0) {
            GdkEvent *ev = p_get_current_event((GtkEventController *)gesture);
            if (ev && p_event_get_type(ev) == PIPA_GDK_TOUCH_BEGIN) {
                GdkDevice *dev = p_event_get_device(ev);
                if (dev && p_device_get_source(dev) == PIPA_GDK_SOURCE_TOUCHSCREEN)
                    return 1;
            }
        }
    }

    return real_gtk_gesture_set_state(gesture, state);
}

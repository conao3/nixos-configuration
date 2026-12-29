#define _GNU_SOURCE
#include "policy.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <X11/Xatom.h>
#include <X11/XKBlib.h>
#include <X11/Xlib.h>
#include <X11/extensions/XInput2.h>

#define MAX_TOUCHPADS 16

static volatile sig_atomic_t g_stop_requested = 0;
static int g_sig_pipe[2] = {-1, -1};

static void on_signal(int signo) {
  (void)signo;
  g_stop_requested = 1;
  if (g_sig_pipe[1] >= 0) {
    const char byte = 1;
    ssize_t unused = write(g_sig_pipe[1], &byte, 1);
    (void)unused;
  }
}

static int ignore_x_error(Display *dpy, XErrorEvent *ev) {
  (void)dpy;
  (void)ev;
  return 0;
}

static int64_t monotonic_ms(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
    return 0;
  }
  return (int64_t)ts.tv_sec * 1000 + (int64_t)(ts.tv_nsec / 1000000);
}

struct touchpad_list {
  int ids[MAX_TOUCHPADS];
  size_t count;
};

static bool device_has_bool_prop(Display *dpy, int deviceid, Atom prop) {
  if (prop == None) {
    return false;
  }
  Atom actual_type = None;
  int actual_format = 0;
  unsigned long nitems = 0;
  unsigned long bytes_after = 0;
  unsigned char *data = NULL;

  int rc = XIGetProperty(
      dpy,
      deviceid,
      prop,
      0,
      1,
      False,
      XA_INTEGER,
      &actual_type,
      &actual_format,
      &nitems,
      &bytes_after,
      &data);
  if (data != NULL) {
    XFree(data);
  }
  return rc == Success && actual_type == XA_INTEGER && actual_format == 8 && nitems >= 1;
}

static void set_device_bool_prop(Display *dpy, int deviceid, Atom prop, unsigned char value) {
  if (prop == None) {
    return;
  }
  XIChangeProperty(
      dpy,
      deviceid,
      prop,
      XA_INTEGER,
      8,
      XIPropModeReplace,
      &value,
      1);
}

static void set_all_tapping(
    Display *dpy,
    const struct touchpad_list *pads,
    Atom prop_tapping,
    unsigned char enabled,
    bool verbose) {
  for (size_t i = 0; i < pads->count; i++) {
    set_device_bool_prop(dpy, pads->ids[i], prop_tapping, enabled);
  }
  if (pads->count > 0) {
    XFlush(dpy);
    if (verbose) {
      fprintf(stderr, "touchpad-tap-guard: tapping=%u (%zu device(s))\n", enabled, pads->count);
    }
  }
}

static void discover_touchpads(
    Display *dpy,
    struct touchpad_list *pads,
    Atom prop_tapping,
    Atom prop_drag_lock,
    bool disable_drag_lock,
    bool currently_suppressed) {
  pads->count = 0;
  int ndevices = 0;
  XIDeviceInfo *devs = XIQueryDevice(dpy, XIAllDevices, &ndevices);
  if (devs == NULL) {
    return;
  }

  for (int i = 0; i < ndevices && pads->count < MAX_TOUCHPADS; i++) {
    if (devs[i].use != XISlavePointer || !devs[i].enabled) {
      continue;
    }
    if (!device_has_bool_prop(dpy, devs[i].deviceid, prop_tapping)) {
      continue;
    }
    int id = devs[i].deviceid;
    pads->ids[pads->count++] = id;

    if (disable_drag_lock && device_has_bool_prop(dpy, id, prop_drag_lock)) {
      set_device_bool_prop(dpy, id, prop_drag_lock, 0);
    }
    set_device_bool_prop(dpy, id, prop_tapping, currently_suppressed ? 0 : 1);
    fprintf(
        stderr,
        "touchpad-tap-guard: managing '%s' (id=%d)\n",
        devs[i].name ? devs[i].name : "unknown",
        id);
  }

  XIFreeDeviceInfo(devs);
  XFlush(dpy);
}

static void usage(FILE *out) {
  fprintf(
      out,
      "Usage: touchpad-tap-guard [--timeout-ms N] [--keep-drag-lock] [--verbose]\n");
}

int main(int argc, char **argv) {
  int64_t timeout_ms = 1200;
  bool disable_drag_lock = true;
  bool verbose = false;

  for (int i = 1; i < argc; i++) {
    if (strcmp(argv[i], "--timeout-ms") == 0 && i + 1 < argc) {
      char *end = NULL;
      long val = strtol(argv[++i], &end, 10);
      if (end == NULL || *end != '\0' || val < 100 || val > 10000) {
        fprintf(stderr, "touchpad-tap-guard: --timeout-ms must be between 100 and 10000\n");
        return 2;
      }
      timeout_ms = (int64_t)val;
    } else if (strcmp(argv[i], "--keep-drag-lock") == 0) {
      disable_drag_lock = false;
    } else if (strcmp(argv[i], "--verbose") == 0) {
      verbose = true;
    } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
      usage(stdout);
      return 0;
    } else {
      usage(stderr);
      return 2;
    }
  }

  if (pipe2(g_sig_pipe, O_CLOEXEC | O_NONBLOCK) != 0) {
    perror("pipe2");
    return 1;
  }

  struct sigaction sa;
  memset(&sa, 0, sizeof(sa));
  sa.sa_handler = on_signal;
  sigemptyset(&sa.sa_mask);
  sigaction(SIGINT, &sa, NULL);
  sigaction(SIGTERM, &sa, NULL);

  Display *dpy = XOpenDisplay(NULL);
  if (dpy == NULL) {
    fprintf(stderr, "touchpad-tap-guard: cannot open X display\n");
    return 1;
  }

  XSetErrorHandler(ignore_x_error);

  int xi_opcode = 0;
  int xi_event = 0;
  int xi_error = 0;
  if (!XQueryExtension(dpy, "XInputExtension", &xi_opcode, &xi_event, &xi_error)) {
    fprintf(stderr, "touchpad-tap-guard: XInputExtension unavailable\n");
    XCloseDisplay(dpy);
    return 1;
  }

  int major = 2;
  int minor = 0;
  if (XIQueryVersion(dpy, &major, &minor) != Success) {
    fprintf(stderr, "touchpad-tap-guard: XInput2 unavailable\n");
    XCloseDisplay(dpy);
    return 1;
  }

  Atom prop_tapping = XInternAtom(dpy, "libinput Tapping Enabled", False);
  Atom prop_drag_lock = XInternAtom(dpy, "libinput Tapping Drag Lock Enabled", False);

  struct tap_guard_state state;
  tap_guard_init(&state, timeout_ms);

  struct touchpad_list pads;
  discover_touchpads(dpy, &pads, prop_tapping, prop_drag_lock, disable_drag_lock, false);

  unsigned char key_mask_bytes[XIMaskLen(XI_LASTEVENT)];
  unsigned char hier_mask_bytes[XIMaskLen(XI_LASTEVENT)];
  memset(key_mask_bytes, 0, sizeof(key_mask_bytes));
  memset(hier_mask_bytes, 0, sizeof(hier_mask_bytes));

  XISetMask(key_mask_bytes, XI_RawKeyPress);
  XISetMask(key_mask_bytes, XI_RawKeyRelease);
  XISetMask(hier_mask_bytes, XI_HierarchyChanged);

  XIEventMask masks[2];
  masks[0].deviceid = XIAllMasterDevices;
  masks[0].mask_len = sizeof(key_mask_bytes);
  masks[0].mask = key_mask_bytes;

  masks[1].deviceid = XIAllDevices;
  masks[1].mask_len = sizeof(hier_mask_bytes);
  masks[1].mask = hier_mask_bytes;

  XISelectEvents(dpy, DefaultRootWindow(dpy), masks, 2);
  XSync(dpy, False);

  bool x_disconnected = false;
  int x_fd = ConnectionNumber(dpy);

  while (!g_stop_requested) {
    while (XPending(dpy) > 0) {
      XEvent ev;
      XNextEvent(dpy, &ev);

      if (ev.type == MappingNotify) {
        XRefreshKeyboardMapping(&ev.xmapping);
        continue;
      }

      if (ev.xcookie.type != GenericEvent || ev.xcookie.extension != xi_opcode) {
        continue;
      }
      if (!XGetEventData(dpy, &ev.xcookie)) {
        continue;
      }

      int evtype = ev.xcookie.evtype;
      if (evtype == XI_RawKeyPress || evtype == XI_RawKeyRelease) {
        const XIRawEvent *raw = (const XIRawEvent *)ev.xcookie.data;
        KeySym sym = XkbKeycodeToKeysym(dpy, (KeyCode)raw->detail, 0, 0);
        enum tap_key_kind kind = tap_classify_keysym((uint32_t)sym);
        enum tap_action act =
            tap_guard_on_key(&state, kind, evtype == XI_RawKeyPress, monotonic_ms());
        if (act == TAP_ACTION_DISABLE) {
          set_all_tapping(dpy, &pads, prop_tapping, 0, verbose);
        }
      } else if (evtype == XI_HierarchyChanged) {
        const XIHierarchyEvent *hev = (const XIHierarchyEvent *)ev.xcookie.data;
        if (hev->flags &
            (XISlaveAdded | XISlaveRemoved | XIDeviceEnabled | XIDeviceDisabled)) {
          discover_touchpads(
              dpy,
              &pads,
              prop_tapping,
              prop_drag_lock,
              disable_drag_lock,
              state.suppressed);
        }
      }

      XFreeEventData(dpy, &ev.xcookie);
    }

    if (tap_guard_on_tick(&state, monotonic_ms()) == TAP_ACTION_ENABLE) {
      set_all_tapping(dpy, &pads, prop_tapping, 1, verbose);
    }

    if (g_stop_requested) {
      break;
    }

    struct pollfd pfds[2] = {
      {.fd = x_fd, .events = POLLIN, .revents = 0},
      {.fd = g_sig_pipe[0], .events = POLLIN, .revents = 0},
    };
    int wait_ms = tap_guard_poll_timeout_ms(&state, monotonic_ms());
    int prc = poll(pfds, 2, wait_ms);
    if (prc < 0 && errno != EINTR) {
      perror("poll");
      break;
    }
    if (pfds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) {
      x_disconnected = true;
      break;
    }
  }

  if (!x_disconnected && state.suppressed) {
    set_all_tapping(dpy, &pads, prop_tapping, 1, verbose);
    XSync(dpy, False);
  }

  if (!x_disconnected) {
    XCloseDisplay(dpy);
  }
  close(g_sig_pipe[0]);
  close(g_sig_pipe[1]);
  return 0;
}

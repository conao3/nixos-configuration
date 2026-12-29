#ifndef TOUCHPAD_TAP_GUARD_POLICY_H
#define TOUCHPAD_TAP_GUARD_POLICY_H

#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <X11/X.h>
#include <X11/keysym.h>
#include <X11/XF86keysym.h>

enum tap_key_kind {
  TAP_KEY_IGNORE = 0,
  TAP_KEY_MODIFIER = 1,
  TAP_KEY_TRIGGER = 2,
};

enum tap_action {
  TAP_ACTION_NONE = 0,
  TAP_ACTION_DISABLE = 1,
  TAP_ACTION_ENABLE = 2,
};

struct tap_guard_state {
  bool suppressed;
  int64_t deadline_ms;
  int64_t timeout_ms;
};

static inline void tap_guard_init(struct tap_guard_state *state, int64_t timeout_ms) {
  state->suppressed = false;
  state->deadline_ms = 0;
  state->timeout_ms = timeout_ms;
}

static inline enum tap_key_kind tap_classify_keysym(uint32_t sym) {
  if (sym == NoSymbol) {
    return TAP_KEY_IGNORE;
  }

  switch (sym) {
  /* Standalone modifiers stay out of trigger keys so Ctrl+Tap, Shift+Tap,
   * Alt+Tap, and Super+Tap continue to work when not actively typing. */
  case XK_Shift_L:
  case XK_Shift_R:
  case XK_Control_L:
  case XK_Control_R:
  case XK_Caps_Lock:
  case XK_Shift_Lock:
  case XK_Meta_L:
  case XK_Meta_R:
  case XK_Alt_L:
  case XK_Alt_R:
  case XK_Super_L:
  case XK_Super_R:
  case XK_Hyper_L:
  case XK_Hyper_R:
  case XK_ISO_Level3_Shift:
  case XK_ISO_Level5_Shift:
  case XK_Mode_switch:
    return TAP_KEY_MODIFIER;

  /* Hardware media, volume, brightness, and radio keys should not disable
   * touchpad tapping while browsing or watching video. */
  case XF86XK_AudioLowerVolume:
  case XF86XK_AudioRaiseVolume:
  case XF86XK_AudioMute:
  case XF86XK_AudioMicMute:
  case XF86XK_AudioPlay:
  case XF86XK_AudioPause:
  case XF86XK_AudioStop:
  case XF86XK_AudioPrev:
  case XF86XK_AudioNext:
  case XF86XK_MonBrightnessUp:
  case XF86XK_MonBrightnessDown:
  case XF86XK_KbdBrightnessUp:
  case XF86XK_KbdBrightnessDown:
  case XF86XK_WLAN:
  case XF86XK_Bluetooth:
  case XF86XK_Display:
  case XF86XK_Sleep:
  case XF86XK_WakeUp:
  case XF86XK_PowerOff:
  case XF86XK_Battery:
  case XF86XK_TouchpadToggle:
  case XF86XK_TouchpadOn:
  case XF86XK_TouchpadOff:
    return TAP_KEY_IGNORE;

  default:
    return TAP_KEY_TRIGGER;
  }
}

static inline enum tap_action tap_guard_on_key(
    struct tap_guard_state *state,
    enum tap_key_kind kind,
    bool is_press,
    int64_t now_ms) {
  if (kind != TAP_KEY_TRIGGER) {
    return TAP_ACTION_NONE;
  }

  if (is_press) {
    state->deadline_ms = now_ms + state->timeout_ms;
    if (!state->suppressed) {
      state->suppressed = true;
      return TAP_ACTION_DISABLE;
    }
    return TAP_ACTION_NONE;
  }

  if (state->suppressed) {
    state->deadline_ms = now_ms + state->timeout_ms;
  }
  return TAP_ACTION_NONE;
}

static inline enum tap_action tap_guard_on_tick(
    struct tap_guard_state *state,
    int64_t now_ms) {
  if (state->suppressed && now_ms >= state->deadline_ms) {
    state->suppressed = false;
    state->deadline_ms = 0;
    return TAP_ACTION_ENABLE;
  }
  return TAP_ACTION_NONE;
}

static inline int tap_guard_poll_timeout_ms(
    const struct tap_guard_state *state,
    int64_t now_ms) {
  if (!state->suppressed) {
    return -1;
  }
  if (now_ms >= state->deadline_ms) {
    return 0;
  }
  int64_t diff = state->deadline_ms - now_ms;
  return diff > INT_MAX ? INT_MAX : (int)diff;
}

#endif

#include "policy.h"

#include <assert.h>
#include <stdio.h>

static void test_normal_typing_and_expiry(void) {
  struct tap_guard_state s;
  tap_guard_init(&s, 1200);

  assert(tap_guard_poll_timeout_ms(&s, 0) == -1);

  /* Key press immediately disables tapping. */
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_a), true, 100) == TAP_ACTION_DISABLE);
  assert(s.suppressed);
  assert(tap_guard_poll_timeout_ms(&s, 100) == 1200);

  /* Second key press while suppressed refreshes deadline without duplicate action. */
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_b), true, 500) == TAP_ACTION_NONE);
  assert(tap_guard_on_tick(&s, 1300) == TAP_ACTION_NONE);
  assert(tap_guard_poll_timeout_ms(&s, 1300) == 400);

  /* Key release refreshes deadline so long key holds get full cooldown after release. */
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_b), false, 800) == TAP_ACTION_NONE);
  assert(tap_guard_on_tick(&s, 1999) == TAP_ACTION_NONE);

  /* Expiry restores tapping. */
  assert(tap_guard_on_tick(&s, 2000) == TAP_ACTION_ENABLE);
  assert(!s.suppressed);
  assert(tap_guard_poll_timeout_ms(&s, 2000) == -1);
}

static void test_modifiers_preserve_ctrl_click_but_suppress_combos(void) {
  struct tap_guard_state s;
  tap_guard_init(&s, 1200);

  /* Holding Ctrl (or CapsLock under ctrl:nocaps) or Shift alone must NOT disable tapping,
   * so Ctrl+Tap and Shift+Tap work normally. */
  assert(tap_classify_keysym(XK_Control_L) == TAP_KEY_MODIFIER);
  assert(tap_classify_keysym(XK_Caps_Lock) == TAP_KEY_MODIFIER);
  assert(tap_classify_keysym(XK_Shift_L) == TAP_KEY_MODIFIER);
  assert(tap_classify_keysym(XK_Alt_L) == TAP_KEY_MODIFIER);
  assert(tap_classify_keysym(XK_Super_L) == TAP_KEY_MODIFIER);

  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_Control_L), true, 100) == TAP_ACTION_NONE);
  assert(!s.suppressed);

  /* Pressing 'n' or 'j' while Ctrl is held (C-n, C-j) MUST immediately disable tapping. */
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_j), true, 150) == TAP_ACTION_DISABLE);
  assert(s.suppressed);
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_j), false, 200) == TAP_ACTION_NONE);

  /* Releasing Ctrl while suppressed does not shorten or extend the trigger deadline. */
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_Control_L), false, 300) == TAP_ACTION_NONE);
  assert(s.deadline_ms == 1400);
  assert(tap_guard_on_tick(&s, 1400) == TAP_ACTION_ENABLE);
}

static void test_navigation_and_ime_keys_trigger_suppression(void) {
  const uint32_t keys[] = {
    XK_Escape,
    XK_Tab,
    XK_Return,
    XK_BackSpace,
    XK_Delete,
    XK_Left,
    XK_Right,
    XK_Up,
    XK_Down,
    XK_Home,
    XK_End,
    XK_Page_Up,
    XK_Page_Down,
    XK_space,
    XK_F9,
  };

  for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); i++) {
    struct tap_guard_state s;
    tap_guard_init(&s, 1200);
    assert(tap_classify_keysym(keys[i]) == TAP_KEY_TRIGGER);
    assert(tap_guard_on_key(&s, tap_classify_keysym(keys[i]), true, 10) == TAP_ACTION_DISABLE);
  }
}

static void test_media_keys_and_idle_release_ignored(void) {
  struct tap_guard_state s;
  tap_guard_init(&s, 1200);

  assert(tap_classify_keysym(NoSymbol) == TAP_KEY_IGNORE);
  assert(tap_classify_keysym(XF86XK_AudioRaiseVolume) == TAP_KEY_IGNORE);
  assert(tap_classify_keysym(XF86XK_MonBrightnessUp) == TAP_KEY_IGNORE);

  assert(
      tap_guard_on_key(&s, tap_classify_keysym(XF86XK_AudioRaiseVolume), true, 10) ==
      TAP_ACTION_NONE);
  assert(!s.suppressed);

  /* Stale key release when already idle must not disable tapping. */
  assert(tap_guard_on_key(&s, tap_classify_keysym(XK_a), false, 50) == TAP_ACTION_NONE);
  assert(!s.suppressed);
}

int main(void) {
  test_normal_typing_and_expiry();
  test_modifiers_preserve_ctrl_click_but_suppress_combos();
  test_navigation_and_ime_keys_trigger_suppression();
  test_media_keys_and_idle_release_ignored();
  puts("touchpad-tap-guard policy tests: OK");
  return 0;
}

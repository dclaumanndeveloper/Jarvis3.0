// Pure press/release gate for the global F8 hold-to-talk. The key may repeat while
// held and a release can arrive without a press (for example after the toggle was
// switched off), so only the first "down" starts and only a held key can stop.
export function createPushToTalkGate(onPress: () => void, onRelease: () => void) {
  let held = false;
  return {
    get held() { return held; },
    handle(phase: unknown) {
      if (phase === "down" && !held) { held = true; onPress(); }
      else if (phase === "up" && held) { held = false; onRelease(); }
    },
    // Switching the shortcut off while the key is down must still stop the recording.
    release() { if (held) { held = false; onRelease(); } },
  };
}

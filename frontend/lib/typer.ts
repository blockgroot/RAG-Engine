/**
 * Types an answer out word by word in the browser.
 *
 * The server used to do this, sleeping 50 ms per word (~15 s for a 300-word
 * answer) while holding one of the shared answer places. It now sends the whole
 * checked answer at once and the browser keeps the same typing effect.
 *
 * Paced by elapsed time, not one word per timer tick: a background tab slows
 * timers to about once a second, and a tick then catches up on every word due.
 */
export const WORD_MS = 50;

export interface Typer {
  /** Queue text; it is shown word by word. */
  push(text: string): void;
  /** Resolves once every queued word has been shown. */
  finish(): Promise<void>;
  /** Drop what is left (an error replaces the answer). */
  stop(): void;
}

export function wordTyper(
  emit: (chunk: string) => void,
  now: () => number = Date.now,
): Typer {
  const queue: string[] = [];
  let start = 0;
  let sent = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onEmpty: (() => void) | undefined;

  const tick = () => {
    timer = undefined;
    const due = Math.floor((now() - start) / WORD_MS) + 1;
    let chunk = "";
    while (sent < due && queue.length) {
      chunk += queue.shift();
      sent++;
    }
    if (chunk) emit(chunk);
    if (queue.length) {
      timer = setTimeout(tick, WORD_MS);
    } else {
      onEmpty?.();
      onEmpty = undefined;
    }
  };

  return {
    push(text) {
      // Trailing whitespace stays with its word, so the pieces join back exactly.
      const words = text.match(/\S+\s*|\s+/g);
      if (!words) return;
      queue.push(...words);
      if (!timer) {
        start = now();
        sent = 0;
        tick();
      }
    },
    finish() {
      if (!queue.length) return Promise.resolve();
      return new Promise((resolve) => {
        onEmpty = resolve;
      });
    },
    stop() {
      if (timer) clearTimeout(timer);
      timer = undefined;
      queue.length = 0;
      onEmpty?.();
      onEmpty = undefined;
    },
  };
}

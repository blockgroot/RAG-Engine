/**
 * The runnable check on the answer typer. From `frontend/`:
 *   npm run check:typer
 */
const { wordTyper, WORD_MS } = await import("../../lib/typer.ts");

let failed = 0;
const check = (ok: boolean, label: string) => {
  if (!ok) failed++;
  console.log(`${ok ? "ok  " : "FAIL"} ${label}`);
};

// Words join back exactly, one per tick, and finish() waits for the last one.
{
  const text = "  You get 25 days\n\nof leave. [1] ";
  const chunks: string[] = [];
  const typer = wordTyper((c) => chunks.push(c));
  const started = Date.now();
  typer.push(text);
  check(chunks.length === 1, "first word is shown at once");
  await typer.finish();
  check(chunks.join("") === text, "pieces join back to the exact answer");
  check(chunks.length > 4, "typed out in several pieces");
  check(Date.now() - started >= (chunks.length - 1) * WORD_MS - 5, "paced at WORD_MS per word");
}

// A throttled (background) tab catches up on every word due, not one per tick.
{
  let clock = 0;
  const chunks: string[] = [];
  const typer = wordTyper((c) => chunks.push(c), () => clock);
  typer.push("one two three four five");
  clock = 10_000;
  await typer.finish();
  check(chunks.length === 2 && chunks.join("") === "one two three four five", "late tick shows everything due");
}

// stop() drops the rest and releases a waiting finish().
{
  const chunks: string[] = [];
  const typer = wordTyper((c) => chunks.push(c));
  typer.push("a b c d e f g h");
  const waiting = typer.finish();
  typer.stop();
  await waiting;
  await new Promise((r) => setTimeout(r, WORD_MS * 3));
  check(chunks.length === 1, "nothing is shown after stop()");
}

// Empty text shows nothing and finish() resolves.
{
  const chunks: string[] = [];
  const typer = wordTyper((c) => chunks.push(c));
  typer.push("");
  await typer.finish();
  check(chunks.length === 0, "empty answer shows nothing");
}

if (failed) {
  console.error(`${failed} check(s) failed`);
  process.exit(1);
}

"use client";

import { useEffect, useRef, useState } from "react";

import type { ActCard, TurnMeta } from "@/lib/api/index";
import { ChatDonePayload } from "@/lib/sse";
import { AnswerFeedback } from "./AnswerFeedback";
import { AskFriend } from "./AskFriend";
import { AnswerText } from "./AnswerText";
import { AnswerProgress } from "./AnswerProgress";
import { ChartIcon, DeepIcon } from "../brand/ModeIcons";
import { Chart } from "./Chart";
import { ProvenanceStripe } from "./ProvenanceStripe";
import { RememberedNote } from "./RememberedNote";

export interface Message {
  role: "user" | "assistant";
  text: string;
  streaming?: boolean;
  /** What the answer has done so far while it streams, latest last. */
  steps?: string[];
  done?: ChatDonePayload;
  /** Sources for an answer loaded from history. A live answer carries them on `done`. */
  cited?: ChatDonePayload["cited"];
  /** The chart for an answer loaded from history. A live answer carries it on `done`. */
  chart?: ChatDonePayload["chart"];
  chartPeriod?: string;
  /** Who answered, for an answer loaded from history. */
  meta?: TurnMeta;
  /** This answer's stored turn, for an answer loaded from history. */
  turnIndex?: number;
  /** Act mode: the draft to approve. Shown by the page, never stored as a turn. */
  /** Act drafts from one request, each approved on its own. */
  acts?: ActCard[] | null;
}

/**
 * Chat bubble for Ask: the answer, its provenance pill and, when picked, the
 * model that answered. A chart's numbers are SQL counts, never the model's.
 */
export function ChatMessageView({
  message,
  conversationId,
  question,
  workspaceId,
  model,
  onEnableChart,
  onDisableChart,
  onAskDeep,
  onChoose,
}: {
  message: Message;
  /** The chat this answer belongs to; with no id there are no thumbs. */
  conversationId?: string | null;
  /** The question this answer replied to. Kept beside the answer so an admin
   *  reading a downvote is not holding half an exchange. */
  question?: string;
  workspaceId?: string | null;
  /** The model picked in the menu; Ask a friend writes its summary with it. */
  model?: string | null;
  /** Turns on Chart mode, for the hint under an answer. Absent = no button. */
  onEnableChart?: () => void;
  /** Turns Chart mode off, for a text question asked in Chart mode. */
  onDisableChart?: () => void;
  /** Asks this answer's question again in Deep analysis. Absent = no button. */
  onAskDeep?: () => void;
  /** Sends a "Which one?" choice's question. Absent = no buttons. */
  onChoose?: (question: string) => void;
}) {
  if (message.role === "user") {
    return <div className="chat-bubble chat-bubble-user">{message.text}</div>;
  }

  const thinking = Boolean(message.streaming && !message.text.trim());
  const chart = message.done?.chart ?? message.chart;
  const points = chart?.points;
  const choices = message.done?.choices ?? message.meta?.choices;

  return (
    <div className="chat-bubble chat-bubble-assistant" data-thinking={thinking || undefined}>
      {message.done ? (
        <ProvenanceStripe
          source={message.done.source}
          agent={message.done.agent}
          connected={message.done.connected_providers ?? undefined}
          attachments={message.done.attachments}
          citations={message.done.citations?.length}
          live={message.done.live_sources}
        />
      ) : message.meta ? (
        // A reopened answer: the same pill, from what the turn kept.
        <ProvenanceStripe
          source={message.meta.source}
          agent={message.meta.agent}
          connected={message.meta.connected_providers}
          attachments={message.meta.attachments}
          citations={message.meta.citation_count}
          live={message.meta.live_sources}
        />
      ) : null}
      {thinking ? (
        <AnswerProgress steps={message.steps} />
      ) : (
        <>
          <AnswerText text={withoutButtonLines(message.text, onChoose ? choices : undefined)} cited={message.streaming ? undefined : message.done?.cited ?? message.cited} />
          {points && points.length > 0 && chart && (
            <div className="chat-chart">
              <Chart
                chart={chart.chart}
                points={points}
                period={message.done?.chart_period || message.chartPeriod || "month"}
                unit={chart.unit}
                groupBy={chart.group_by}
                splitBy={chart.split_by}
                ordered={Boolean(chart.table)}
                blankLabels={chart.blank_labels ?? undefined}
                seriesUnits={chart.series_units}
                // The rows behind the bars, shown on hover, not under the chart.
                details={chart.details}
              />
              {Array.isArray(chart.missing) && chart.missing.length > 0 && (
                <p className="viz-panel-caveat">Not found: {chart.missing.join(", ")}</p>
              )}
              {chart.explain && (
                // What each bar/point IS, in words, so a number is never
                // left for the reader to decode from its unit.
                <p className="viz-panel-explain">{chart.explain}</p>
              )}
              {chart.caveat && (
                <p className="muted viz-panel-caveat">{chart.caveat}</p>
              )}
              {chart.measured_since && (
                <p className="muted viz-panel-since">
                  Measured since{" "}
                  {new Date(chart.measured_since).toLocaleDateString(undefined, {
                    day: "numeric",
                    month: "short",
                    year: "numeric",
                  })}
                </p>
              )}
            </div>
          )}
          {message.streaming && <span className="chat-stream-caret" aria-hidden />}
          {(message.done?.model ?? message.meta?.model) && (
            <span className="chat-model-tag">
              Answered by {message.done?.model ?? message.meta?.model}
            </span>
          )}
          {message.done?.chart_hint && onEnableChart && (
            <button type="button" className="chat-chart-hint" onClick={onEnableChart}>
              <ChartIcon /> Turn on Chart
            </button>
          )}
          {message.done?.ask_hint && onDisableChart && (
            <button type="button" className="chat-chart-hint" onClick={onDisableChart}>
              Turn off Chart
            </button>
          )}
          {onChoose && !!choices?.length && (
            <ChoicePicker choices={choices} onChoose={onChoose} />
          )}
          {message.done?.deep_hint && onAskDeep && (
            <button type="button" className="chat-chart-hint" onClick={onAskDeep}>
              <DeepIcon /> Try Deep analysis
            </button>
          )}
          {message.done?.github_link_hint && (
            <a className="chat-chart-hint" href="/account">
              Link your GitHub account
            </a>
          )}
          {(message.done?.ask_friend ?? message.meta?.ask_friend) && conversationId && question && (
            <AskFriend
              conversationId={conversationId}
              question={question}
              workspaceId={workspaceId}
              model={model}
              turnIndex={message.done?.turn_index ?? message.turnIndex}
              sent={message.meta?.ask_friend_sent}
            />
          )}
          {message.done?.remembered && message.done.remembered.length > 0 && (
            <RememberedNote facts={message.done.remembered} />
          )}
          {message.done && conversationId && question && (
            <AnswerFeedback
              conversationId={conversationId}
              question={question}
              done={message.done}
              workspaceId={workspaceId}
            />
          )}
        </>
      )}
    </div>
  );
}

export { DeepIcon } from "../brand/ModeIcons";

/** A "Which one?" reply's options as one numbered list, like an assistant's
 *  own option picker: a click (or its number key) re-asks with that option,
 *  once; the picked row stays marked. Typing anything else in the box below
 *  is the "something else" answer, so there is no extra row for it. */
function ChoicePicker({ choices, onChoose }: {
  choices: { label: string; ask: string }[];
  onChoose: (question: string) => void;
}) {
  const [picked, setPicked] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const pick = (i: number) => {
    if (picked !== null) return;
    setPicked(i);
    onChoose(choices[i].ask);
  };
  useEffect(() => {
    if (picked !== null) return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.metaKey || e.ctrlKey || e.altKey || t?.closest("input, textarea, select, [contenteditable]")) return;
      // A reopened chat may hold several pickers: the keys belong to the newest.
      const all = document.querySelectorAll(".chat-choices");
      if (all[all.length - 1] !== box.current) return;
      const n = Number(e.key);
      if (n >= 1 && n <= choices.length) { e.preventDefault(); pick(n - 1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  return (
    <div ref={box} className="chat-choices" role="group" aria-label="Pick one">
      {choices.map((c, i) => (
        <button key={c.label} type="button" className="chat-choice"
          data-picked={picked === i || undefined} disabled={picked !== null}
          onClick={() => pick(i)}>
          <span className="chat-choice-num" aria-hidden>{i + 1}</span>
          <span className="chat-choice-label">{c.label}</span>
          <span className="chat-choice-go" aria-hidden>{picked === i ? "✓" : "→"}</span>
        </button>
      ))}
      <p className="chat-choices-foot">Or type your own answer below</p>
    </div>
  );
}

/** An ask-back's text lists its options ("- Sick leave") for Slack, a reopened
 *  chat and the follow-up rewrite; here each is a button, so those exact lines
 *  are not shown twice. Only a line that IS a button's label is dropped. */
function withoutButtonLines(text: string, choices?: { label: string }[]): string {
  if (!choices?.length) return text;
  const labels = new Set(choices.map((c) => `- ${c.label}`));
  return text.split("\n").filter((line) => !labels.has(line.trim())).join("\n").trimEnd();
}

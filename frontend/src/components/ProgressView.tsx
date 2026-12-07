import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { percent, plural, typeLabel } from "../format";
import { moduleQuery, useLibrary, useModules } from "../library";
import { Status, useTask } from "../task";
import type { Calibration, ProgressItem } from "../types";
import { CONFIDENCE_LABELS } from "./GradingCard";
import { RefreshIcon } from "./Icons";
import { PageHeader } from "./PageHeader";

function Meter({ label, share, color = "bg-accent-500" }: { label: string; share: number; color?: string }) {
  return (
    <div>
      <div className="flex justify-between text-xs font-semibold">
        <span className="text-slate-300">{label}</span><span className="text-white">{percent(share)}</span>
      </div>
      <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-ink-700" aria-hidden="true">
        <div className={`h-full rounded-full ${color}`} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  );
}

function SmallBar({ share, color }: { share: number; color: string }) {
  return (
    <div className="h-1.5 overflow-hidden rounded-full bg-ink-700" aria-hidden="true">
      <div className={`h-full rounded-full ${color}`} style={{ width: `${share * 100}%` }} />
    </div>
  );
}

function SourceProgress({ row }: { row: ProgressItem }) {
  const { documents } = useLibrary();
  const doc = documents.find((item) => item.document_id === row.document_id);
  const answered = row.questions_mastered + row.questions_to_review;
  return (
    <section className="panel-card p-6">
      <div className="flex flex-wrap items-start justify-between gap-6">
        <div className="min-w-0">
          <h2 className="truncate font-display text-xl font-bold text-white">{row.filename || row.document_id}</h2>
          <p className="mt-1 text-xs text-slate-400">
            {doc && `${typeLabel(doc)} · `}{plural(answered, "question")} answered · {row.questions_to_review} to review ·{" "}
            {row.covered_chunks} of {row.chunk_count} parts quizzed
          </p>
        </div>
        <div className="w-full space-y-3 sm:w-72">
          <Meter label="Coverage" share={row.coverage} color="bg-slate-300" />
          <Meter label="Mastery" share={row.mastery} />
        </div>
      </div>
      {row.topics.length > 1 && (
        <table className="mt-6 w-full text-left">
          <thead>
            <tr className="text-[11px] tracking-wider text-slate-400 uppercase">
              <th className="pb-2 font-semibold">Topic</th>
              <th className="hidden pb-2 font-semibold sm:table-cell">Coverage</th>
              <th className="hidden pb-2 font-semibold sm:table-cell">Mastery</th>
              <th className="pb-2"><span className="sr-only">Values</span></th>
            </tr>
          </thead>
          <tbody>
            {row.topics.map((topic) => {
              const coverage = topic.chunk_count ? topic.covered_chunks / topic.chunk_count : 0;
              return (
                <tr key={topic.title} className="border-t border-ink-700">
                  <td className="py-3 pr-4 text-sm text-slate-200">{topic.title}</td>
                  <td className="hidden w-48 py-3 pr-4 sm:table-cell"><SmallBar share={coverage} color="bg-slate-300" /></td>
                  <td className="hidden w-48 py-3 pr-4 sm:table-cell"><SmallBar share={topic.mastery} color="bg-accent-500" /></td>
                  <td className="py-3 text-xs whitespace-nowrap text-slate-400">
                    {topic.covered_chunks ? `${percent(coverage)} covered · ${percent(topic.mastery)} mastered` : "Not quizzed yet"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function ConfidencePart({ data }: { data: Calibration }) {
  const rated = data.levels.filter((level) => level.count > 0);
  return (
    <section className="panel-card p-6" aria-labelledby="confidence-title">
      <h2 id="confidence-title" className="font-display text-xl font-bold text-white">Confidence</h2>
      {!rated.length ? (
        <p className="mt-3 text-sm text-slate-300">Rate how sure you are when you answer, and your results show here.</p>
      ) : (
        <>
          <ul className="mt-3 space-y-1 text-sm text-slate-200">
            {rated.map((level) => (
              <li key={level.confidence}>
                {CONFIDENCE_LABELS[level.confidence]}: {Math.round(level.correct / level.count * 100)}% correct ({level.correct} of {level.count})
              </li>
            ))}
          </ul>
          <h3 className="caps mt-5">Sure, but wrong</h3>
          {data.sure_but_wrong.length ? (
            <ul className="mt-2 space-y-1.5 text-sm text-slate-200">
              {data.sure_but_wrong.map((item, i) => <li key={i}>{item.question}</li>)}
            </ul>
          ) : <p className="mt-2 text-sm text-slate-300">No such answers.</p>}
        </>
      )}
    </section>
  );
}

export function ProgressView() {
  const { progress, dueCount, loadProgress } = useLibrary();
  const { modules, moduleId } = useModules();
  const moduleName = modules.find((item) => item.module_id === moduleId)?.name;
  const task = useTask();
  const load = useCallback(() => task.run("Loading…", loadProgress), [task.run, loadProgress]);
  const [calibration, setCalibration] = useState<Calibration | null>(null);
  // A failed request only hides the Confidence part; the rest of Progress stays.
  const requests = useRef(0);  // a reply to an older request must not replace a newer one
  const loadCalibration = useCallback(() => {
    const mine = ++requests.current;
    api<Calibration>("GET", `/calibration${moduleQuery(moduleId, true)}`).then(
      (reply) => { if (mine === requests.current) setCalibration(reply); },
      () => { if (mine === requests.current) setCalibration(null); });
  }, [moduleId]);
  useEffect(() => { load(); loadCalibration(); }, [load, loadCalibration]);  // fresh numbers each time the view opens
  const answered = progress.reduce((sum, row) => sum + row.questions_mastered + row.questions_to_review, 0);
  const correct = progress.reduce((sum, row) => sum + row.questions_mastered, 0);
  const tiles: [string, number | string, string][] = [
    ["Questions answered", answered, "text-white"],
    ["Correct now", correct, "text-white"],
    ["Due for review", dueCount ?? "–", "text-accent-400"],
  ];
  return (
    <section className="min-w-0 flex-1 overflow-y-auto bg-ink-900" aria-labelledby="progress-title">
      <PageHeader title="Progress"
        actions={<button type="button" className="btn-secondary" onClick={() => { load(); loadCalibration(); }} disabled={task.busy}><RefreshIcon size={14} /> Refresh</button>}>
        {moduleName && `Module: ${moduleName}. `}Coverage: the parts of a source you were quizzed on. Mastery: how much of it you answered correctly.
      </PageHeader>
      <div className="max-w-5xl space-y-6 px-6 py-6 sm:px-8">
        <Status status={task.status} />
        <div className="grid grid-cols-3 gap-3">
          {tiles.map(([label, value, color]) => (
            <div key={label} className="panel-card p-4">
              <p className="text-xs font-semibold text-slate-400">{label}</p>
              <p className={`mt-2 font-display text-4xl font-extrabold ${color}`}>{value}</p>
            </div>
          ))}
        </div>
        {calibration && <ConfidencePart data={calibration} />}
        {progress.map((row) => <SourceProgress key={row.document_id} row={row} />)}
        {!progress.length && !task.status && <p className="panel-card px-5 py-4 text-sm text-slate-300">No quiz answers yet. Start a practice quiz from the knowledge base.</p>}
      </div>
    </section>
  );
}

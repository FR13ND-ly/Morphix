import { DecimalPipe, PercentPipe, registerLocaleData } from '@angular/common';
import localeRo from '@angular/common/locales/ro';
import { HttpClient } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { finalize, map, switchMap } from 'rxjs';
import { ChartSeries, LineChart } from '../shared/line-chart';
import { MiniGrid } from '../shared/mini-grid';
import { SimulationsApi, simulationErrorMessage } from '../simulations/simulations-api';
import { ObjectState } from '../simulations/simulation.models';
import { ExperimentSummary, JumpRow, QuestionExample, Regime } from './experiments.models';

// Numbers on this page use Romanian formatting ("97,5%").
registerLocaleData(localeRo);

export type ExperimentTab = 'data' | 'next' | 'jump' | 'questions' | 'rule30';

export const REGIMES: Regime[] = ['extinct', 'still', 'oscillating', 'unsettled'];
export const REGIME_NAMES: Record<Regime, string> = {
  extinct: 'dispare',
  still: 'stabilă',
  oscillating: 'oscilează',
  unsettled: 'nestabilizată până la N',
};

@Component({
  selector: 'app-experiments-page',
  imports: [DecimalPipe, LineChart, MiniGrid, PercentPipe],
  templateUrl: './experiments-page.html',
})
export class ExperimentsPage {
  private readonly http = inject(HttpClient);
  private readonly api = inject(SimulationsApi);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private playTimer?: ReturnType<typeof setInterval>;

  readonly regimes = REGIMES;
  readonly regimeNames = REGIME_NAMES;
  readonly tabs: { id: ExperimentTab; name: string }[] = [
    { id: 'data', name: 'Date' },
    { id: 'next', name: 'Pasul următor' },
    { id: 'jump', name: 'Salt peste k pași' },
    { id: 'questions', name: 'Întrebări' },
    { id: 'rule30', name: 'Rule 30' },
  ];

  readonly summary = signal<ExperimentSummary | null>(null);
  readonly error = signal('');
  readonly tab = signal<ExperimentTab>('data');
  readonly opening = signal<string | null>(null);
  readonly openError = signal('');

  // "Pasul următor": Rust trajectory against the NN rolling out on its own.
  readonly demoIndex = signal(0);
  readonly demoStep = signal(0);
  readonly demoPlaying = signal(false);
  readonly demo = computed(() => this.summary()?.next_step.demos[this.demoIndex()] ?? null);

  // "Salt peste k pași".
  readonly selectedJumpK = signal('4');
  readonly gameOfLifeKs = computed(() => Object.keys(this.summary()?.horizon?.game_of_life ?? {}));
  // Falls back to the first k when a run was made without the preferred one.
  readonly jumpK = computed(() => {
    const ks = this.gameOfLifeKs();
    return ks.includes(this.selectedJumpK()) ? this.selectedJumpK() : (ks[0] ?? '');
  });
  readonly ruleKs = computed(() => Object.keys(this.summary()?.horizon?.rule_30 ?? {}));
  readonly jumpCharts = computed(() => {
    const horizon = this.summary()?.horizon;
    if (!horizon) return null;
    const chart = (rows: Record<string, JumpRow>) => {
      const ks = Object.keys(rows);
      const series: ChartSeries[] = [
        { name: 'NN: celule corecte', values: ks.map((k) => rows[k].nn.accuracy) },
        { name: 'Grilă neschimbată', values: ks.map((k) => rows[k].unchanged) },
        { name: 'NN: grile complet corecte', values: ks.map((k) => rows[k].nn.exact_grid_accuracy) },
      ];
      return { x: ks.map(Number), series };
    };
    return { gameOfLife: chart(horizon.game_of_life), rule30: chart(horizon.rule_30) };
  });

  readonly jumpTables = computed(() => {
    const horizon = this.summary()?.horizon;
    if (!horizon) return [];
    return [
      { name: 'Game of Life', rows: horizon.game_of_life, ks: Object.keys(horizon.game_of_life) },
      { name: 'Rule 30', rows: horizon.rule_30, ks: Object.keys(horizon.rule_30) },
    ];
  });

  // "Întrebări".
  readonly regimeFilter = signal<Regime | 'all'>('all');
  readonly questionExamples = computed(() => {
    const filter = this.regimeFilter();
    const examples = this.summary()?.questions?.examples ?? [];
    return filter === 'all' ? examples : examples.filter((item) => item.truth.regime === filter);
  });
  readonly questionAccuracy = computed(() => {
    const table = this.summary()?.questions?.table ?? [];
    return table.map((row) => ({ ...row, width: row.accuracy * 100 }));
  });
  readonly trainingChart = computed(() => {
    const history = this.summary()?.questions?.history ?? [];
    return {
      x: history.map((row) => row.epoch),
      series: [{ name: 'Acuratețe regim pe validare', values: history.map((row) => row.validation_accuracy) }],
    };
  });

  // "Rule 30": the first bits of the center column, 100 per row.
  readonly centerRows = computed(() => {
    const bits = this.summary()?.horizon?.center.first_bits ?? '';
    const rows: string[] = [];
    for (let start = 0; start + 100 <= bits.length; start += 100) rows.push(bits.slice(start, start + 100));
    return rows;
  });

  constructor() {
    this.destroyRef.onDestroy(() => clearInterval(this.playTimer));
    this.http
      .get<ExperimentSummary>('/experiments/summary.json')
      .pipe(takeUntilDestroyed())
      .subscribe({
        next: (summary) => this.summary.set(summary),
        error: () =>
          this.error.set(
            'Rezultatele nu au fost găsite. Rulează experimentele și apoi experiments/presentation.py.',
          ),
      });
  }

  select(tab: ExperimentTab) {
    this.tab.set(tab);
    this.pauseDemo();
  }

  chooseDemo(event: Event) {
    this.pauseDemo();
    this.demoIndex.set(Number((event.target as HTMLSelectElement).value));
    this.demoStep.set(0);
  }

  setDemoStep(event: Event) {
    this.pauseDemo();
    this.demoStep.set(Number((event.target as HTMLInputElement).value));
  }

  toggleDemo() {
    if (this.demoPlaying()) {
      this.pauseDemo();
      return;
    }
    const last = (this.demo()?.rust.length ?? 1) - 1;
    if (this.demoStep() >= last) this.demoStep.set(0);
    this.demoPlaying.set(true);
    this.playTimer = setInterval(() => {
      if (this.demoStep() >= last) {
        this.pauseDemo();
        return;
      }
      this.demoStep.update((step) => step + 1);
    }, 220);
  }

  pauseDemo() {
    clearInterval(this.playTimer);
    this.demoPlaying.set(false);
  }

  isCorrect(example: QuestionExample) {
    return example.truth.regime === example.prediction.regime;
  }

  confidence(example: QuestionExample) {
    return example.prediction.probabilities[example.prediction.regime];
  }

  heatColor(value: number, row: number[]) {
    const total = row.reduce((sum, item) => sum + item, 0) || 1;
    return `color-mix(in oklab, var(--series-1) ${Math.round((value / total) * 100)}%, var(--chart-surface))`;
  }

  heatText(value: number, row: number[]) {
    const total = row.reduce((sum, item) => sum + item, 0) || 1;
    return value / total > 0.55 ? '#ffffff' : 'currentColor';
  }

  kernelColor(value: number) {
    return `color-mix(in oklab, var(--series-1) ${Math.round(Math.min(1, value / 0.25) * 100)}%, var(--chart-surface))`;
  }

  /** Saves a Game of Life world in the app so the exact analyzer can answer live. */
  openInSimulator(key: string, grid: string[], seed: number) {
    if (this.opening()) return;
    this.opening.set(key);
    this.openError.set('');
    this.api
      .getExample('game-of-life')
      .pipe(
        map((example) => ({
          automaton: example.automaton,
          initial_world: {
            cells: grid.map((row) =>
              [...row].map((value): ObjectState => ({ type_id: Number(value), properties: {} })),
            ),
            agents: [],
          },
          generations: 0,
          seed,
          save_history: true,
        })),
        switchMap((request) => this.api.run(request)),
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.opening.set(null)),
      )
      .subscribe({
        next: (response) => void this.router.navigate(['/simulations', response.id]),
        error: (error: unknown) => this.openError.set(simulationErrorMessage(error)),
      });
  }

  /** Saves the Rule 30 example (one live cell) and opens it. */
  openRule30() {
    if (this.opening()) return;
    this.opening.set('rule-30');
    this.openError.set('');
    this.api
      .getExample('rule-30')
      .pipe(
        map((example) => ({ ...example, generations: 0, save_history: true })),
        switchMap((request) => this.api.run(request)),
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.opening.set(null)),
      )
      .subscribe({
        next: (response) => void this.router.navigate(['/simulations', response.id]),
        error: (error: unknown) => this.openError.set(simulationErrorMessage(error)),
      });
  }

  totalExamples() {
    return (this.summary()?.datasets ?? []).reduce((sum, row) => sum + row.examples, 0);
  }

  modelCount() {
    const summary = this.summary();
    if (!summary) return 0;
    return (
      3 + // Game of Life one step, three seeds
      1 + // diffusion
      Object.keys(summary.horizon?.game_of_life ?? {}).length +
      Object.keys(summary.horizon?.rule_30 ?? {}).length +
      (summary.horizon ? 1 : 0) +
      (summary.questions ? 2 : 0)
    );
  }
}

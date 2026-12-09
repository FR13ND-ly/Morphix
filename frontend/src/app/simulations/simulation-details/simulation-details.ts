import { DatePipe, JsonPipe, KeyValuePipe } from '@angular/common';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { catchError, finalize, of, Subscription, switchMap, throwError } from 'rxjs';
import { SimulationsApi, simulationErrorMessage } from '../simulations-api';
import { ChartSeries, LineChart } from '../../shared/line-chart';
import {
  Agent,
  AnalysisResponse,
  ObjectState,
  Position,
  SimulationGeneration,
  StoredSimulation,
} from '../simulation.models';

@Component({
  imports: [DatePipe, JsonPipe, KeyValuePipe, LineChart, ReactiveFormsModule],
  selector: 'app-simulation-details',
  styleUrl: './simulation-details.css',
  templateUrl: './simulation-details.html',
})
export class SimulationDetails {
  private readonly api = inject(SimulationsApi);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private stepSubscription?: Subscription;
  private deleteSubscription?: Subscription;
  private analysisSubscription?: Subscription;
  private readonly lookAhead = 3;
  private prefetchPaused = false;
  private stopped = false;
  private playTimer?: ReturnType<typeof setTimeout>;

  readonly loading = signal(true);
  readonly error = signal('');
  readonly stepError = signal('');
  readonly advancing = signal(false);
  readonly prefetching = signal(false);
  readonly confirmingDelete = signal(false);
  readonly deleting = signal(false);
  readonly deleteError = signal('');
  readonly simulation = signal<StoredSimulation | null>(null);
  readonly bulkTarget = signal<number | null>(null);
  readonly bulkCount = new FormControl(10, { nonNullable: true });
  readonly colorProperty = new FormControl('', { nonNullable: true });
  readonly propertyNames = computed(() => [
    ...new Set(
      this.simulation()?.request.automaton.object_types.flatMap((type) =>
        Object.keys(type.properties),
      ) ?? [],
    ),
  ]);
  readonly analyzing = signal(false);
  readonly analysisError = signal('');
  readonly analysis = signal<AnalysisResponse | null>(null);
  readonly preview = signal<SimulationGeneration | null>(null);
  readonly analysisForm = new FormGroup({
    generation: new FormControl(50, {
      nonNullable: true,
      validators: [
        Validators.required,
        Validators.min(0),
        Validators.max(1000),
        Validators.pattern(/^\d+$/),
      ],
    }),
    type_id: new FormControl(0, { nonNullable: true }),
    pattern: new FormControl('', { nonNullable: true }),
    use_current_world: new FormControl(false, { nonNullable: true }),
    compare_prediction: new FormControl(false, { nonNullable: true }),
  });
  readonly playing = signal(false);
  readonly playDelay = new FormControl(250, { nonNullable: true });
  readonly selectedIndex = signal(0);
  readonly selectedCell = signal<Position | null>(null);
  readonly generation = computed(
    () => this.preview() ?? this.simulation()?.history[this.selectedIndex()] ?? null,
  );
  readonly inspectedState = computed(() => {
    const position = this.selectedCell();
    return position ? (this.generation()?.world.cells[position.row]?.[position.col] ?? null) : null;
  });
  readonly agentsByCell = computed(() => {
    const positions = new Map<string, Agent[]>();
    for (const agent of this.generation()?.world.agents ?? []) {
      const key = agent.position.row + ',' + agent.position.col;
      const agents = positions.get(key) ?? [];
      agents.push(agent);
      positions.set(key, agents);
    }
    return positions;
  });
  readonly inspectedAgents = computed(() => {
    const position = this.selectedCell();
    return position ? (this.agentsByCell().get(position.row + ',' + position.col) ?? []) : [];
  });
  readonly gridWidth = computed(() => {
    const columns = this.generation()?.world.cells[0]?.length ?? 1;
    return Math.max(336, Math.min(440, columns * 20 + columns - 1));
  });
  private readonly typeColors = computed(() => {
    const colors = [
      'var(--world-empty)',
      'var(--world-filled)',
      'var(--world-type-2)',
      'var(--world-type-3)',
      'var(--world-type-4)',
    ];
    return new Map(
      this.simulation()?.request.automaton.object_types.map((type, index) => [
        type.id,
        colors[index % colors.length],
      ]) ?? [],
    );
  });
  /** Number of cells and agents of each type over the saved generations. */
  readonly population = computed(() => {
    const saved = this.simulation();
    if (!saved || saved.history.length < 2) return null;
    const types = saved.request.automaton.object_types;
    const shown = types.length > 1 ? types.slice(1) : types;
    const series: ChartSeries[] = shown
      .map((type) => ({
        name: type.name,
        values: saved.history.map(
          (frame) =>
            frame.world.cells.reduce(
              (total, row) => total + row.filter((cell) => cell.type_id === type.id).length,
              0,
            ) + frame.world.agents.filter((agent) => agent.state.type_id === type.id).length,
        ),
      }))
      .filter((item) => item.values.some((value) => value !== item.values[0]))
      .slice(0, 4);
    return series.length
      ? { x: saved.history.map((frame) => frame.generation), series }
      : null;
  });
  /** One-row worlds (such as Rule 30) drawn as a space-time diagram: one row per generation. */
  readonly spaceTime = computed(() => {
    const saved = this.simulation();
    if (!saved || saved.history.length < 2 || saved.history[0].world.cells.length !== 1) return null;
    const frames = saved.history.slice(-96);
    const background = saved.request.automaton.object_types[0]?.id ?? 0;
    const width = frames[0].world.cells[0].length;
    const cells = frames.flatMap((frame, row) =>
      frame.world.cells[0].flatMap((cell, col) =>
        cell.type_id === background ? [] : [{ row, col, color: this.typeColor(cell.type_id) }],
      ),
    );
    return {
      width,
      height: frames.length,
      cells,
      first: saved.history.length - frames.length,
      generations: frames.map((frame) => frame.generation),
    };
  });
  private readonly typeNames = computed(
    () =>
      new Map(
        this.simulation()?.request.automaton.object_types.map((type) => [type.id, type.name]) ?? [],
      ),
  );

  constructor() {
    this.destroyRef.onDestroy(() => {
      this.pause();
      this.stopped = true;
      this.stepSubscription?.unsubscribe();
      this.analysisSubscription?.unsubscribe();
    });
    this.route.paramMap
      .pipe(
        switchMap((params) => {
          this.pause();
          this.simulation.set(null);
          this.stepSubscription?.unsubscribe();
          this.deleteSubscription?.unsubscribe();
          this.analysisSubscription?.unsubscribe();
          this.analyzing.set(false);
          this.analysis.set(null);
          this.analysisError.set('');
          this.preview.set(null);
          this.colorProperty.setValue('');
          this.bulkTarget.set(null);
          this.confirmingDelete.set(false);
          this.deleteError.set('');
          this.prefetchPaused = false;
          this.advancing.set(false);
          this.stepError.set('');
          this.loading.set(true);
          this.error.set('');
          this.selectedIndex.set(0);
          this.selectedCell.set(null);
          const id = params.get('id') ?? '';
          const request = /^[1-9]\d*$/.test(id)
            ? this.api.get(id)
            : throwError(() => new Error('ID-ul simulării este invalid.'));
          return request.pipe(
            catchError((error: unknown) => {
              this.error.set(simulationErrorMessage(error));
              return of(null);
            }),
          );
        }),
        takeUntilDestroyed(),
      )
      .subscribe((simulation) => {
        this.simulation.set(simulation);
        this.loading.set(false);
        // The first type is usually the background (dead, empty), so count the next one.
        const types = simulation?.request.automaton.object_types ?? [];
        this.analysisForm.controls.type_id.setValue((types[1] ?? types[0])?.id ?? 0);
        this.prepareAhead();
      });
  }

  selectFrame(index: number) {
    if (this.confirmingDelete() || this.deleting() || this.bulkTarget() !== null) return;
    const length = this.simulation()?.history.length ?? 0;
    if (Number.isInteger(index) && index >= 0 && index < length) {
      this.selectedIndex.set(index);
      this.preview.set(null);
      this.advancing.set(false);
      this.prepareAhead();
    }
  }

  next() {
    const saved = this.simulation();
    const current = this.generation();
    if (
      this.preview() ||
      this.advancing() ||
      this.confirmingDelete() ||
      this.deleting() ||
      !saved ||
      !current
    )
      return;
    this.stepError.set('');
    if (this.selectedIndex() < saved.history.length - 1) {
      this.selectFrame(this.selectedIndex() + 1);
      return;
    }
    this.advancing.set(true);
    this.prefetchPaused = false;
    this.fetchNext();
  }

  togglePlay() {
    if (this.playing()) {
      this.pause();
      return;
    }
    if (
      !this.simulation() ||
      this.preview() ||
      this.bulkTarget() !== null ||
      this.confirmingDelete() ||
      this.deleting()
    )
      return;
    this.stepError.set('');
    this.playing.set(true);
    this.scheduleTick();
  }

  pause() {
    clearTimeout(this.playTimer);
    this.playing.set(false);
  }

  /** Shows the next generation at a fixed pace; waits while the server computes it. */
  private scheduleTick() {
    clearTimeout(this.playTimer);
    this.playTimer = setTimeout(() => {
      if (!this.playing()) return;
      if (
        this.stopped ||
        this.stepError() ||
        this.preview() ||
        this.bulkTarget() !== null ||
        this.confirmingDelete() ||
        this.deleting()
      ) {
        this.pause();
        return;
      }
      if (!this.advancing()) this.next();
      this.scheduleTick();
    }, this.playDelay.value);
  }

  /** Opens a saved generation picked on a chart or on the space-time diagram. */
  showGeneration(generation: number) {
    const index = this.simulation()?.history.findIndex((frame) => frame.generation === generation);
    if (index !== undefined && index >= 0) {
      this.pause();
      this.selectFrame(index);
    }
  }

  advanceMany() {
    const saved = this.simulation();
    const current = this.generation();
    if (
      !saved ||
      !current ||
      this.preview() ||
      this.advancing() ||
      this.confirmingDelete() ||
      this.deleting()
    )
      return;
    const count = this.bulkCount.value;
    const target = current.generation + count;
    if (!Number.isSafeInteger(count) || count < 1 || !Number.isSafeInteger(target)) {
      this.stepError.set('Numărul de pași trebuie să fie un întreg pozitiv.');
      return;
    }
    this.stepError.set('');
    const cached = saved.history.findIndex((frame) => frame.generation === target);
    if (cached >= 0) {
      this.selectFrame(cached);
      return;
    }
    this.bulkTarget.set(target);
    this.selectedIndex.set(saved.history.length - 1);
    this.advancing.set(true);
    this.prefetchPaused = false;
    this.fetchNext();
  }

  stopAdvance() {
    this.bulkTarget.set(null);
    this.advancing.set(false);
    this.prefetchPaused = true;
  }

  analyze() {
    const saved = this.simulation();
    if (!saved || this.analyzing() || this.confirmingDelete() || this.deleting()) return;
    this.analysisError.set('');
    if (this.analysisForm.invalid) {
      this.analysisError.set('N trebuie să fie un întreg între 0 și 1000.');
      return;
    }
    const form = this.analysisForm.getRawValue();
    if (form.use_current_world && form.pattern.trim()) {
      this.analysisError.set('Alege un tipar sau starea completă afișată, fără a le combina.');
      return;
    }
    let pattern: number[][] | undefined;
    if (form.pattern.trim()) {
      const rows = form.pattern.trim().split(/\s*\/\s*|\n/);
      if (rows.some((row) => !/^\d+(?:[ ,]+\d+)*$/.test(row.trim()))) {
        this.analysisError.set('Tiparul trebuie să aibă rânduri nevide, cu ID-uri întregi.');
        return;
      }
      pattern = rows.map((row) => row.trim().split(/[ ,]+/).map(Number));
      if (
        pattern.some(
          (row) =>
            row.length === 0 ||
            row.length !== pattern![0].length ||
            row.some((id) => !Number.isInteger(id) || id < 0 || id > 255),
        )
      ) {
        this.analysisError.set(
          'Tiparul trebuie să aibă rânduri egale, cu ID-uri întregi între 0 și 255.',
        );
        return;
      }
    }
    this.analyzing.set(true);
    this.analysis.set(null);
    this.analysisSubscription = this.api
      .analyze(saved.id, {
        generation: form.generation,
        type_id: form.type_id,
        pattern,
        ...(form.use_current_world ? { target_world: this.generation()!.world } : {}),
        compare_prediction: form.compare_prediction,
      })
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.analyzing.set(false)),
      )
      .subscribe({
        next: (result) => this.analysis.set(result),
        error: (error: unknown) => this.analysisError.set(simulationErrorMessage(error)),
      });
  }

  showAnalysis() {
    const result = this.analysis();
    if (!result || this.bulkTarget() !== null || this.confirmingDelete() || this.deleting()) return;
    this.pause();
    this.selectedCell.set(null);
    this.preview.set({ generation: result.generation, world: result.world });
  }

  returnToSaved() {
    this.preview.set(null);
    this.selectedCell.set(null);
    this.prepareAhead();
  }

  private prepareAhead() {
    const saved = this.simulation();
    if (this.bulkTarget() !== null) {
      this.fetchNext();
      return;
    }
    if (
      !saved ||
      this.preview() ||
      saved.request.save_history === false ||
      this.prefetchPaused ||
      this.confirmingDelete() ||
      this.deleting()
    )
      return;
    if (saved.history.length - 1 - this.selectedIndex() < this.lookAhead) {
      this.fetchNext();
    }
  }

  private fetchNext() {
    const saved = this.simulation();
    const last = saved?.history.at(-1);
    if (
      this.stopped ||
      this.prefetching() ||
      this.confirmingDelete() ||
      this.deleting() ||
      !saved ||
      !last
    )
      return;
    this.prefetching.set(true);
    let succeeded = false;
    this.stepSubscription = this.api
      .step(saved.id, last.generation)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => {
          this.prefetching.set(false);
          if (succeeded && !this.stopped && this.simulation()?.id === saved.id) this.prepareAhead();
        }),
      )
      .subscribe({
        next: (snapshot) => {
          const latest = this.simulation();
          if (!latest || latest.id !== saved.id) return;
          const history =
            latest.request.save_history === false ? [snapshot] : [...latest.history, snapshot];
          this.simulation.set({
            ...latest,
            request: { ...latest.request, generations: snapshot.generation },
            history,
          });
          if (this.advancing()) this.selectedIndex.set(history.length - 1);
          if (this.bulkTarget() !== null && snapshot.generation >= this.bulkTarget()!)
            this.bulkTarget.set(null);
          this.advancing.set(this.bulkTarget() !== null);
          succeeded = true;
        },
        error: (error: unknown) => {
          this.prefetchPaused = true;
          if (this.advancing()) this.stepError.set(simulationErrorMessage(error));
          this.advancing.set(false);
          this.bulkTarget.set(null);
        },
      });
  }

  changeFrame(event: Event) {
    this.selectFrame(Number((event.target as HTMLSelectElement).value));
  }

  askDelete() {
    if (this.deleting() || !this.simulation()) return;
    this.pause();
    this.confirmingDelete.set(true);
    this.deleteError.set('');
    this.prefetchPaused = true;
    this.advancing.set(false);
    this.bulkTarget.set(null);
    this.analysisSubscription?.unsubscribe();
  }

  cancelDelete() {
    if (this.deleting()) return;
    this.confirmingDelete.set(false);
    this.deleteError.set('');
    this.prefetchPaused = false;
    this.prepareAhead();
  }

  confirmDelete() {
    const saved = this.simulation();
    if (!saved || !this.confirmingDelete() || this.deleting()) return;
    this.deleting.set(true);
    this.deleteError.set('');
    this.deleteSubscription = this.api
      .delete(saved.id)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.deleting.set(false)),
      )
      .subscribe({
        next: () => {
          this.stopped = true;
          this.stepSubscription?.unsubscribe();
          this.analysisSubscription?.unsubscribe();
          void this.router.navigate(['/simulations']);
        },
        error: (error: unknown) => this.deleteError.set(simulationErrorMessage(error)),
      });
  }

  typeName(id: number) {
    return this.typeNames().get(id) ?? `Tip ${id}`;
  }

  typeColor(id: number) {
    return this.typeColors().get(id) ?? 'var(--world-empty)';
  }

  cellColor(state: ObjectState) {
    const name = this.colorProperty.value;
    const property = this.simulation()?.request.automaton.object_types.find(
      (type) => type.id === state.type_id,
    )?.properties[name];
    const value = state.properties[name];
    if (!property || value === undefined) return this.typeColor(state.type_id);
    const span = property.max_value - property.min_value;
    const ratio = span === 0 ? 0 : Math.max(0, Math.min(1, (value - property.min_value) / span));
    return `hsl(215 50% ${96 - ratio * 66}%)`;
  }
}

import { DatePipe, JsonPipe, KeyValuePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { catchError, finalize, of, Subscription, switchMap, throwError } from 'rxjs';
import { SimulationsApi, simulationErrorMessage } from '../simulations-api';
import {
  Agent,
  NetworkOption,
  NetworkRollout,
  ObjectState,
  Position,
  StoredSimulation,
} from '../simulation.models';
import { SimulationQuestions } from '../simulation-questions/simulation-questions';
import { CellGrid, typeColorMap } from './cell-grid';
import { differingCells, NetworkChart, romanianDe } from './network-chart';
import { PairChart, PairRow, shortNumber } from './pair-chart';

function mayUseNetwork(saved: StoredSimulation) {
  return saved.request.initial_world.agents.length === 0;
}

const OUTSIDE_NETWORK =
  'Rețelele neuronale învață reguli pe celule; agenții (ecosistemele) nu pot fi învățați.';

function heat(value: number, low: number, high: number) {
  const ratio = high > low ? Math.max(0, Math.min(1, (value - low) / (high - low))) : 0;
  return `hsl(215 50% ${96 - ratio * 66}%)`;
}

function tinyNumber(value: number) {
  return value > 0 && value < 0.001 ? '< 0,001' : shortNumber(value);
}

function mean(grid: number[][]) {
  const cells = grid.flat();
  return cells.length ? cells.reduce((sum, value) => sum + value, 0) / cells.length : 0;
}

@Component({
  imports: [
    CellGrid,
    DatePipe,
    JsonPipe,
    KeyValuePipe,
    NetworkChart,
    PairChart,
    ReactiveFormsModule,
    RouterLink,
    SimulationQuestions,
  ],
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
  private networkSubscription?: Subscription;
  private networkFetching = false;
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
  readonly colorProperty = new FormControl('', { nonNullable: true });
  readonly propertyNames = computed(() => [
    ...new Set(
      this.simulation()?.request.automaton.object_types.flatMap((type) =>
        Object.keys(type.properties),
      ) ?? [],
    ),
  ]);
  readonly questionsOpened = signal(false);
  readonly networkStatus = signal<'off' | 'loading' | 'ready' | 'error'>('off');
  readonly networkOff = signal('');
  readonly networkError = signal('');
  readonly network = signal<NetworkRollout | null>(null);
  readonly networkChoices = signal<NetworkOption[]>([]);
  readonly fittingChoices = computed(() => this.networkChoices().filter((option) => option.fits));
  readonly otherChoices = computed(() => this.networkChoices().filter((option) => !option.fits));
  readonly networkTrainable = signal(false);
  readonly chosenNetwork = signal<string | null>(null);
  readonly comparison = computed(() => this.network()?.comparison ?? 'cells');
  readonly networkView = computed(() => this.networkStatus() === 'ready');
  readonly networkBeyond = computed(() => {
    const generation = this.generation()?.generation ?? 0;
    const max = this.network()?.max_generation;
    return max !== undefined && generation > max ? max : null;
  });
  readonly addTarget = signal(0);
  readonly adding = computed(
    () => (this.simulation()?.request.generations ?? Infinity) < this.addTarget(),
  );
  readonly addCount = new FormControl(10, { nonNullable: true });
  readonly playing = signal(false);
  readonly playDelay = new FormControl(250, { nonNullable: true });
  readonly selectedIndex = signal(0);
  readonly selectedCell = signal<Position | null>(null);
  readonly generation = computed(() => this.simulation()?.history[this.selectedIndex()] ?? null);
  readonly networkGrid = computed(() => {
    const generation = this.generation()?.generation;
    return generation === undefined
      ? null
      : (this.network()?.generations[generation]?.network ?? null);
  });
  readonly simulatorColors = computed(
    () =>
      this.generation()?.world.cells.map((row) =>
        row.map((cell) => this.typeColor(cell.type_id)),
      ) ?? [],
  );
  readonly networkColors = computed(
    () => this.networkGrid()?.map((row) => row.map((id) => this.typeColor(id))) ?? [],
  );
  readonly shares = computed(() => {
    const rollout = this.network();
    const types = this.simulation()?.request.automaton.object_types ?? [];
    if (!rollout || rollout.comparison !== 'proportions') return [];
    const share = (grid: number[][], id: number) => {
      const cells = grid.flat();
      return cells.length ? cells.filter((cell) => cell === id).length / cells.length : 0;
    };
    return types.map((type) => ({
      id: type.id,
      name: type.name,
      rows: rollout.generations.map(
        (frame): PairRow => ({
          generation: frame.generation,
          simulator: share(frame.simulator, type.id),
          network: share(frame.network, type.id),
        }),
      ),
    }));
  });
  readonly shareTable = computed(() => {
    const shares = this.shares();
    return (shares[0]?.rows ?? [])
      .map((row, index) => ({
        generation: row.generation,
        cells: shares.map((type) => ({
          simulator: shortNumber(type.rows[index].simulator, true),
          network: shortNumber(type.rows[index].network, true),
        })),
      }))
      .reverse();
  });
  readonly valueFrame = computed(() => {
    const generation = this.generation()?.generation;
    const rollout = this.network();
    if (generation === undefined || rollout?.comparison !== 'values') return null;
    return rollout.generations[generation]?.values ?? null;
  });
  readonly valueView = computed(() => {
    const frame = this.valueFrame();
    if (!frame) return null;
    const all = [...frame.simulator.flat(), ...frame.network.flat()];
    const low = Math.min(...all);
    const high = Math.max(...all);
    const precision = this.network()?.kind === 'sandpile' ? 0.5 : 0.05;
    const wrong = frame.simulator.map((row, r) =>
      row.map((value, c) => Math.abs(value - frame.network[r][c]) > precision),
    );
    const count = wrong.flat().filter(Boolean).length;
    return {
      low: shortNumber(low),
      high: shortNumber(high),
      simulator: frame.simulator.map((row) => row.map((value) => heat(value, low, high))),
      network: frame.network.map((row) => row.map((value) => heat(value, low, high))),
      errors: wrong.map((row) =>
        row.map((cell) => (cell ? 'var(--error-cell)' : 'var(--color-muted)')),
      ),
      wrong,
      text:
        count === 0
          ? `toate celulele la cel mult ${shortNumber(precision)} · eroarea medie ${tinyNumber(frame.mean_error)}`
          : `${count === 1 ? '1 celulă' : `${count} ${romanianDe(count)}celule`} peste ${shortNumber(precision)} · eroarea maximă ${shortNumber(frame.max_error)}`,
    };
  });
  readonly valueRows = computed(() =>
    (this.network()?.generations ?? []).flatMap((frame): PairRow[] =>
      frame.values
        ? [
            {
              generation: frame.generation,
              simulator: mean(frame.values.simulator),
              network: mean(frame.values.network),
            },
          ]
        : [],
    ),
  );
  readonly valueName = computed(() => this.network()?.rule?.split(' · ')[0] ?? 'valoarea');
  readonly background = computed(() => this.simulation()?.request.automaton.object_types[0]?.id ?? 0);
  readonly wrongCells = computed(() => {
    const grid = this.networkGrid();
    const cells = this.generation()?.world.cells;
    return grid && cells
      ? cells.map((row, r) => row.map((cell, c) => cell.type_id !== grid[r][c]))
      : null;
  });
  readonly differenceColors = computed(
    () =>
      this.wrongCells()?.map((row) =>
        row.map((wrong) => (wrong ? 'var(--error-cell)' : 'var(--color-muted)')),
      ) ?? [],
  );
  readonly differenceText = computed(() => {
    const wrong = this.wrongCells();
    return wrong ? differingCells(wrong.flat().filter(Boolean).length) : '—';
  });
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
  private readonly typeColors = computed(() =>
    typeColorMap(this.simulation()?.request.automaton.object_types ?? []),
  );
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
  readonly spaceTimeDiagrams = computed(() => {
    const simulator = this.spaceTime();
    if (!simulator) return [];
    const rollout = this.networkStatus() === 'ready' ? this.network() : null;
    if (!rollout || rollout.comparison !== 'cells')
      return [{ title: '', ...simulator, wrong: [] as Position[] }];
    const background = this.simulation()?.request.automaton.object_types[0]?.id ?? 0;
    const cells: { row: number; col: number; color: string }[] = [];
    const wrong: Position[] = [];
    simulator.generations.forEach((generation, row) => {
      const frame = rollout.generations[generation];
      frame?.network[0].forEach((id, col) => {
        if (id !== background) cells.push({ row, col, color: this.typeColor(id) });
        if (id !== frame.simulator[0][col]) wrong.push({ row, col });
      });
    });
    return [
      { title: 'Simulatorul', ...simulator, wrong: [] as Position[] },
      { title: 'Rețeaua neuronală', ...simulator, cells, wrong },
    ];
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
      this.networkSubscription?.unsubscribe();
    });
    this.route.paramMap
      .pipe(
        switchMap((params) => {
          this.pause();
          this.simulation.set(null);
          this.stepSubscription?.unsubscribe();
          this.deleteSubscription?.unsubscribe();
          this.networkSubscription?.unsubscribe();
          this.networkFetching = false;
          this.network.set(null);
          this.networkChoices.set([]);
          this.networkTrainable.set(false);
          this.chosenNetwork.set(this.route.snapshot.queryParamMap.get('model'));
          this.networkStatus.set('off');
          this.networkOff.set('');
          this.addTarget.set(0);
          this.networkError.set('');
          this.questionsOpened.set(false);
          this.colorProperty.setValue('');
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
        if (simulation && mayUseNetwork(simulation)) this.loadNetwork();
        else if (simulation) this.networkOff.set(OUTSIDE_NETWORK);
        this.prepareAhead();
      });
  }

  chooseNetwork(event: Event) {
    const id = (event.target as HTMLSelectElement).value;
    this.chosenNetwork.set(id);
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { model: id },
      replaceUrl: true,
    });
    this.loadNetwork();
  }

  loadNetwork() {
    const saved = this.simulation();
    if (!saved) return;
    this.networkSubscription?.unsubscribe();
    this.network.set(null);
    this.networkStatus.set('loading');
    this.networkOff.set('');
    this.networkError.set('');
    let succeeded = false;
    this.networkFetching = true;
    this.networkSubscription = this.api
      .network(saved.id, 0, this.chosenNetwork())
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => {
          this.networkFetching = false;
          if (succeeded) this.syncNetwork();
        }),
      )
      .subscribe({
        next: (rollout) => {
          this.networkChoices.set(rollout.networks);
          this.networkTrainable.set(rollout.trainable);
          if (!rollout.available) {
            this.networkOff.set(rollout.reason ?? 'Nicio rețea din catalog nu se potrivește.');
            this.networkStatus.set('off');
            return;
          }
          this.network.set(rollout);
          this.networkStatus.set('ready');
          succeeded = true;
        },
        error: (error: unknown) => {
          if (error instanceof HttpErrorResponse && error.status === 422 && this.chosenNetwork()) {
            this.chosenNetwork.set(null);
            this.loadNetwork();
            return;
          }
          if (error instanceof HttpErrorResponse && error.status === 422) {
            this.networkOff.set(simulationErrorMessage(error));
            this.networkStatus.set('off');
            return;
          }
          this.networkError.set(simulationErrorMessage(error));
          this.networkStatus.set('error');
        },
      });
  }

  private syncNetwork() {
    const saved = this.simulation();
    const known = this.network();
    if (!saved || !known || this.networkStatus() !== 'ready' || this.networkFetching) return;
    const from = known.generations.length;
    if (from > Math.min(saved.request.generations, known.max_generation)) return;
    let succeeded = false;
    this.networkFetching = true;
    this.networkSubscription = this.api
      .network(saved.id, from, known.network)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => {
          this.networkFetching = false;
          if (succeeded) this.syncNetwork();
        }),
      )
      .subscribe({
        next: (more) => {
          if (this.simulation()?.id !== saved.id || this.network() !== known) return;
          this.network.set({ ...more, generations: [...known.generations, ...more.generations] });
          succeeded = true;
        },
        error: (error: unknown) => {
          this.networkError.set(simulationErrorMessage(error));
          this.networkStatus.set('error');
        },
      });
  }

  toggleAdding() {
    const saved = this.simulation();
    if (!saved || this.confirmingDelete() || this.deleting()) return;
    if (this.adding()) {
      this.addTarget.set(0);
      return;
    }
    const count = this.addCount.value;
    if (!Number.isInteger(count) || count < 1 || count > 1000) {
      this.stepError.set('Alege între 1 și 1000 de generații noi.');
      return;
    }
    this.stepError.set('');
    this.prefetchPaused = false;
    this.addTarget.set(saved.request.generations + count);
    this.prepareAhead();
  }

  openQuestions(dialog: HTMLDialogElement) {
    this.pause();
    this.questionsOpened.set(true);
    dialog.showModal();
  }

  selectFrame(index: number) {
    if (this.confirmingDelete() || this.deleting()) return;
    const length = this.simulation()?.history.length ?? 0;
    if (Number.isInteger(index) && index >= 0 && index < length) {
      this.selectedIndex.set(index);
      this.advancing.set(false);
      this.prepareAhead();
    }
  }

  next() {
    const saved = this.simulation();
    const current = this.generation();
    if (this.advancing() || this.confirmingDelete() || this.deleting() || !saved || !current)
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
    if (!this.simulation() || this.confirmingDelete() || this.deleting()) return;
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
      if (this.stopped || this.stepError() || this.confirmingDelete() || this.deleting()) {
        this.pause();
        return;
      }
      if (!this.advancing() && !this.waitingForNetwork()) this.next();
      this.scheduleTick();
    }, this.playDelay.value);
  }

  showGeneration(generation: number) {
    const index = this.simulation()?.history.findIndex((frame) => frame.generation === generation);
    if (index !== undefined && index >= 0) {
      this.pause();
      this.selectFrame(index);
    }
  }

  private waitingForNetwork() {
    const next = this.simulation()?.history[this.selectedIndex() + 1];
    const known = this.network();
    return (
      this.networkStatus() === 'ready' &&
      !!next &&
      !!known &&
      next.generation <= known.max_generation &&
      next.generation >= known.generations.length
    );
  }

  private prepareAhead() {
    const saved = this.simulation();
    if (!saved || this.prefetchPaused || this.confirmingDelete() || this.deleting()) return;
    const behind =
      saved.request.save_history !== false &&
      saved.history.length - 1 < this.selectedIndex() + this.lookAhead;
    if (behind || this.adding()) {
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
          this.advancing.set(false);
          succeeded = true;
          this.syncNetwork();
        },
        error: (error: unknown) => {
          this.prefetchPaused = true;
          if (this.advancing() || this.adding()) this.stepError.set(simulationErrorMessage(error));
          this.advancing.set(false);
          this.addTarget.set(0);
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
    this.addTarget.set(0);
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
          this.networkSubscription?.unsubscribe();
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

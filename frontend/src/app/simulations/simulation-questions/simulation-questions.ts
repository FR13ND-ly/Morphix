import {
  Component,
  computed,
  DestroyRef,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  WritableSignal,
} from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, finalize, Observable, of, switchMap } from 'rxjs';
import { CellGrid, typeColorMap } from '../simulation-details/cell-grid';
import { differingCells } from '../simulation-details/network-chart';
import { SimulationsApi, simulationErrorMessage } from '../simulations-api';
import {
  AnalysisRequest,
  AnalysisResponse,
  NetworkRollout,
  StoredSimulation,
  World,
} from '../simulation.models';

interface Answer {
  lead: string;
  rest: string;
}

const GLIDER = [
  [0, 1, 0],
  [0, 0, 1],
  [1, 1, 1],
];

@Component({
  selector: 'app-simulation-questions',
  imports: [CellGrid],
  templateUrl: './simulation-questions.html',
})
export class SimulationQuestions {
  private readonly api = inject(SimulationsApi);
  private readonly destroyRef = inject(DestroyRef);

  readonly simulation = input.required<StoredSimulation>();
  readonly network = input<NetworkRollout | null>(null);
  readonly closed = output<void>();

  readonly tabs = ['Starea', 'Stabilizare', 'Configurație', 'Câte celule', 'Ciclu'];
  readonly tab = signal(0);

  readonly types = computed(() => this.simulation().request.automaton.object_types);
  private readonly colors = computed(() => typeColorMap(this.types()));
  readonly cellTotal = computed(() => {
    const cells = this.simulation().request.initial_world.cells;
    return cells.length * (cells[0]?.length ?? 0);
  });
  readonly networkLast = computed(() => (this.network()?.generations.length ?? 0) - 1);

  readonly generationText = signal('50');
  readonly generation = computed(() => {
    const text = this.generationText().trim();
    return /^\d+$/.test(text) && Number(text) <= 1000 ? Number(text) : null;
  });
  readonly typeId = linkedSignal(() => (this.types()[1] ?? this.types()[0])?.id ?? 0);

  readonly horizon = computed(() => {
    const cells = Math.max(1, this.cellTotal());
    const properties = Math.max(
      0,
      ...this.types().map((type) => Object.keys(type.properties).length),
    );
    return Math.max(
      0,
      Math.min(
        1000,
        Math.floor(2_000_000 / (cells * (properties + 1))) - 1,
        Math.floor(20_000_000 / (cells * 9)) - 1,
      ),
    );
  });

  readonly pattern = linkedSignal(() => {
    const cells = this.simulation().request.initial_world.cells;
    const [background, figure] = [
      this.types()[0]?.id ?? 0,
      (this.types()[1] ?? this.types()[0])?.id ?? 0,
    ];
    return GLIDER.slice(0, Math.min(3, cells.length)).map((row) =>
      row.slice(0, Math.min(3, cells[0]?.length ?? 0)).map((bit) => (bit ? figure : background)),
    );
  });

  readonly atGeneration = signal<AnalysisResponse | null>(null);
  readonly atGenerationError = signal('');
  readonly atGenerationBusy = signal(false);
  readonly longRun = signal<AnalysisResponse | null>(null);
  readonly longRunError = signal('');
  readonly longRunBusy = signal(false);
  private readonly worlds = signal(new Map<number, World>());
  private readonly requestedWorlds = new Set<number>();

  constructor() {
    toObservable(
      computed(() => {
        const generation = this.generation();
        return generation === null ? null : { generation, type_id: this.typeId() };
      }),
    )
      .pipe(
        switchMap((query) => this.ask(query, this.atGenerationBusy, this.atGenerationError)),
        takeUntilDestroyed(),
      )
      .subscribe((result) => this.atGeneration.set(result));

    toObservable(
      computed(() => ({
        generation: this.horizon(),
        type_id: this.types()[0]?.id ?? 0,
        pattern: this.pattern(),
      })),
    )
      .pipe(
        switchMap((query) => this.ask(query, this.longRunBusy, this.longRunError)),
        takeUntilDestroyed(),
      )
      .subscribe((result) => {
        this.longRun.set(result);
        const wanted = [
          result?.pattern?.found_at,
          result?.repetition?.first_generation,
          result?.repetition?.repeated_generation,
        ];
        for (const generation of wanted) {
          if (generation !== null && generation !== undefined) this.loadWorld(generation);
        }
      });
  }

  private ask(
    query: Omit<AnalysisRequest, 'compare_prediction'> | null,
    busy: WritableSignal<boolean>,
    error: WritableSignal<string>,
  ): Observable<AnalysisResponse | null> {
    error.set('');
    if (!query) return of(null);
    busy.set(true);
    return this.api.analyze(this.simulation().id, { ...query, compare_prediction: false }).pipe(
      catchError((failure: unknown) => {
        error.set(simulationErrorMessage(failure));
        return of(null);
      }),
      finalize(() => busy.set(false)),
    );
  }

  private loadWorld(generation: number) {
    if (this.requestedWorlds.has(generation)) return;
    this.requestedWorlds.add(generation);
    this.api
      .analyze(this.simulation().id, {
        generation,
        type_id: this.types()[0]?.id ?? 0,
        compare_prediction: false,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (result) =>
          this.worlds.update((worlds) => new Map(worlds).set(generation, result.world)),
        error: () => this.requestedWorlds.delete(generation),
      });
  }

  moveTab(event: KeyboardEvent) {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = (this.tab() + step + this.tabs.length) % this.tabs.length;
    this.tab.set(next);
    const list = event.currentTarget as HTMLElement;
    list.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus();
  }

  setGeneration(event: Event) {
    this.generationText.set((event.target as HTMLInputElement).value);
  }

  setType(event: Event) {
    this.typeId.set(Number((event.target as HTMLSelectElement).value));
  }

  cycleCell(row: number, col: number) {
    const ids = this.types().map((type) => type.id);
    this.pattern.update((pattern) =>
      pattern.map((line, r) =>
        line.map((id, c) =>
          r === row && c === col ? ids[(ids.indexOf(id) + 1) % ids.length] : id,
        ),
      ),
    );
  }

  typeName(id: number) {
    return this.types().find((type) => type.id === id)?.name ?? `Tip ${id}`;
  }

  typeColor(id: number) {
    return this.colors().get(id) ?? 'var(--world-empty)';
  }

  private colorsOf(world: World) {
    return world.cells.map((row) => row.map((cell) => this.typeColor(cell.type_id)));
  }

  readonly state = computed(() => {
    const result = this.atGeneration();
    if (!result) return null;
    const network = this.network()?.generations[result.generation]?.network ?? null;
    const wrong = network
      ? result.world.cells.map((row, r) => row.map((cell, c) => cell.type_id !== network[r][c]))
      : null;
    return {
      generation: result.generation,
      simulator: this.colorsOf(result.world),
      network: network?.map((row) => row.map((id) => this.typeColor(id))) ?? null,
      wrong,
      differences: wrong
        ? wrong.map((row) => row.map((cell) => (cell ? 'var(--error-cell)' : 'var(--color-muted)')))
        : null,
      differenceText: wrong ? differingCells(wrong.flat().filter(Boolean).length) : '—',
    };
  });

  readonly stable = computed<Answer | null>(() => {
    const result = this.longRun();
    if (!result) return null;
    const repeat = result.repetition;
    if (result.stable_from !== null)
      return { lead: `De la generația ${result.stable_from}.`, rest: '' };
    if (repeat?.proven_cycle) {
      return {
        lead: 'Niciodată.',
        rest: `Oscilează cu perioada ${repeat.period} de la generația ${repeat.first_generation}.`,
      };
    }
    if (!result.deterministic) return { lead: 'Nedovedit.', rest: 'Regulile sunt aleatorii.' };
    return { lead: `Nu până la generația ${result.generation}.`, rest: this.searchNote(result) };
  });

  readonly found = computed<Answer | null>(() => {
    const result = this.longRun();
    const pattern = result?.pattern;
    if (!result || !pattern) return null;
    if (pattern.found_at !== null) {
      return {
        lead: `Da, la generația ${pattern.found_at}.`,
        rest: pattern.position
          ? `Rândul ${pattern.position.row}, coloana ${pattern.position.col}.`
          : '',
      };
    }
    if (pattern.absence_proven) return { lead: 'Nu, niciodată.', rest: 'Ciclul nu o conține.' };
    return { lead: `Nu până la generația ${result.generation}.`, rest: '' };
  });

  readonly match = computed(() => {
    const pattern = this.longRun()?.pattern;
    const world = pattern?.found_at != null ? this.worlds().get(pattern.found_at) : undefined;
    const position = pattern?.position;
    if (!world || !position) return null;
    const [height, width] = [this.pattern().length, this.pattern()[0]?.length ?? 0];
    const background = this.types()[0]?.id;
    return world.cells.map((row, r) =>
      row.map((cell, c) => {
        const inside =
          r >= position.row &&
          r < position.row + height &&
          c >= position.col &&
          c < position.col + width;
        if (!inside) return this.typeColor(cell.type_id);
        return cell.type_id === background ? 'var(--color-accent-soft)' : 'var(--color-accent)';
      }),
    );
  });

  readonly cycle = computed<Answer | null>(() => {
    const result = this.longRun();
    if (!result) return null;
    const repeat = result.repetition;
    if (repeat?.proven_cycle) return { lead: `Da, perioada ${repeat.period}.`, rest: '' };
    if (repeat) {
      return {
        lead: 'Nedovedit.',
        rest: `Generația ${repeat.first_generation} reapare la ${repeat.repeated_generation}, dar regulile sunt aleatorii.`,
      };
    }
    return { lead: `Nu până la generația ${result.generation}.`, rest: this.searchNote(result) };
  });

  readonly cycleWorlds = computed(() => {
    const repeat = this.longRun()?.repetition;
    const first = repeat ? this.worlds().get(repeat.first_generation) : undefined;
    const again = repeat ? this.worlds().get(repeat.repeated_generation) : undefined;
    return repeat && first && again
      ? {
          first: { generation: repeat.first_generation, colors: this.colorsOf(first) },
          again: { generation: repeat.repeated_generation, colors: this.colorsOf(again) },
        }
      : null;
  });

  private searchNote(result: AnalysisResponse) {
    return result.repetition_search_complete
      ? ''
      : 'Căutarea repetițiilor s-a oprit la limita de memorie.';
  }
}

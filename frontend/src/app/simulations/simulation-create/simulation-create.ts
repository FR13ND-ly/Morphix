import { Component, computed, DestroyRef, effect, inject, signal } from '@angular/core';
import { KeyValuePipe } from '@angular/common';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import {
  catchError,
  combineLatest,
  finalize,
  map,
  Observable,
  of,
  startWith,
  Subscription,
  switchMap,
} from 'rxjs';
import { NetworksApi } from '../../networks/networks-api';
import { NetworkMatch } from '../../networks/networks.models';
import { NetworkTraining } from '../../networks/network-training';
import { SimulationsApi, simulationErrorMessage } from '../simulations-api';
import {
  InitialTypeSettings,
  InterpretationResponse,
  SimulationPreparationRequest,
  SimulationRequest,
  World,
} from '../simulation.models';
import { WorldInitializer } from '../world-initializer';
import { RulePartsPipe } from '../rule-summary-pipe';
import { DESCRIPTION_EXAMPLES, DescriptionExample } from '../description-examples';

const TYPE_COLORS = [
  'var(--world-empty)',
  'var(--world-filled)',
  'var(--world-type-2)',
  'var(--world-type-3)',
  'var(--world-type-4)',
];

@Component({
  imports: [ReactiveFormsModule, RulePartsPipe, KeyValuePipe, NetworkTraining, RouterLink],
  selector: 'app-simulation-create',
  styleUrl: './simulation-create.css',
  templateUrl: './simulation-create.html',
})
export class SimulationCreate {
  private readonly api = inject(SimulationsApi);
  private readonly networks = inject(NetworksApi);
  private readonly initializer = inject(WorldInitializer);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private requestSubscription?: Subscription;

  readonly busy = signal<'loading' | 'interpreting' | 'validating' | 'running' | null>(null);
  readonly error = signal('');
  readonly message = signal('');
  readonly validated = signal(false);
  readonly configuration = signal<SimulationRequest | null>(null);
  readonly description = new FormControl('', { nonNullable: true });
  readonly descriptionForm = new FormGroup({ description: this.description });
  readonly interpretation = signal<InterpretationResponse | null>(null);
  readonly readyInterpretation = computed(() => {
    const response = this.interpretation();
    return response?.status === 'ready' ? response : null;
  });
  readonly automaton = computed(
    () => this.configuration()?.automaton ?? this.readyInterpretation()?.automaton ?? null,
  );
  readonly fixedWorld = computed(() => {
    const response = this.readyInterpretation();
    return (
      this.configuration()?.initial_world ??
      (response?.initialization.kind === 'fixed' ? response.initialization.world : null)
    );
  });
  readonly dimensions = signal({ rows: 20, columns: 20 });
  readonly initialTypes = signal<InitialTypeSettings[]>([]);
  readonly source = signal('');
  readonly editingGrid = signal(false);
  readonly maxSeed = Number.MAX_SAFE_INTEGER;
  readonly parameters = new FormGroup({
    randomize: new FormControl(true, { nonNullable: true }),
    saveHistory: new FormControl(true, { nonNullable: true }),
    seed: new FormControl(0, {
      nonNullable: true,
      validators: [
        Validators.required,
        Validators.min(0),
        Validators.max(this.maxSeed),
        Validators.pattern(/^\d+$/),
      ],
    }),
  });
  readonly gridSize = new FormGroup({
    rows: new FormControl(1, {
      nonNullable: true,
      validators: [
        Validators.required,
        Validators.min(1),
        Validators.max(100000),
        Validators.pattern(/^\d+$/),
      ],
    }),
    columns: new FormControl(1, {
      nonNullable: true,
      validators: [
        Validators.required,
        Validators.min(1),
        Validators.max(100000),
        Validators.pattern(/^\d+$/),
      ],
    }),
  });
  readonly newCellType = computed(() => {
    const typeId = this.fixedWorld()?.cells[0]?.[0]?.type_id;
    return this.automaton()?.object_types.find((type) => type.id === typeId);
  });
  readonly example = new FormControl('game-of-life', { nonNullable: true });
  readonly examples = [
    { id: 'game-of-life', name: 'Game of Life' },
    { id: 'forest-fire', name: 'Incendiu de pădure' },
    { id: 'diffusion', name: 'Difuzie' },
    { id: 'artificial-ecosystem', name: 'Ecosistem cu agenți' },
    { id: 'rule-30', name: 'Rule 30' },
  ];
  readonly descriptionExamples = DESCRIPTION_EXAMPLES;
  readonly trainingOpen = signal(false);
  readonly trainingShown = computed(() => {
    const state = this.networkMatch();
    const automaton = this.automaton();
    if (this.networks.isFor(automaton) && (this.networks.job() || this.networks.starting()))
      return true;
    if (state?.status !== 'ready' || !state.match.trainable) return false;
    return this.trainingOpen() || !state.match.network;
  });
  readonly fittingNetworks = computed(() => {
    const state = this.networkMatch();
    return state?.status === 'ready' ? state.match.networks.filter((option) => option.fits) : [];
  });
  readonly otherNetworks = computed(() => {
    const state = this.networkMatch();
    return state?.status === 'ready' ? state.match.networks.filter((option) => !option.fits) : [];
  });
  readonly chosenNetwork = signal<string | null>(null);
  readonly selectedNetwork = computed(() => {
    const fitting = this.fittingNetworks();
    const chosen = this.chosenNetwork();
    return fitting.some((option) => option.id === chosen) ? chosen : (fitting[0]?.id ?? null);
  });
  readonly networkMatch = signal<
    { status: 'loading' } | { status: 'ready'; match: NetworkMatch } | { status: 'error'; message: string } | null
  >(null);

  constructor() {
    this.destroyRef.onDestroy(() => this.requestSubscription?.unsubscribe());
    this.parameters.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.clearValidation());
    this.description.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.clearConfiguration());
    combineLatest([toObservable(this.automaton), toObservable(this.networks.changes)])
      .pipe(
        switchMap(([automaton]) =>
          automaton
            ? this.networks.match(automaton).pipe(
                map((match) => ({ status: 'ready' as const, match })),
                catchError((error: unknown) =>
                  of({ status: 'error' as const, message: simulationErrorMessage(error) }),
                ),
                startWith({ status: 'loading' as const }),
              )
            : of(null),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((state) => this.networkMatch.set(state));
    effect(() => {
      const job = this.networks.job();
      if (job?.status === 'done' && job.network && this.networks.isFor(this.automaton())) {
        this.chosenNetwork.set(job.network);
        this.trainingOpen.set(false);
      }
    });
  }

  chooseNetwork(event: Event) {
    this.chosenNetwork.set((event.target as HTMLSelectElement).value);
  }

  interpret() {
    if (this.busy()) return;
    this.clearConfiguration();
    if (!this.description.value.trim()) {
      this.description.markAsTouched();
      this.error.set('Scrie o descriere înainte de interpretare.');
      return;
    }
    this.source.set('Descriere');
    this.busy.set('interpreting');
    this.requestSubscription = this.api
      .interpret({ description: this.description.value })
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.busy.set(null)),
      )
      .subscribe({
        next: (response) => {
          this.interpretation.set(response);
          if (response.status === 'ready') {
            const world =
              response.initialization.kind === 'fixed' ? response.initialization.world : null;
            this.dimensions.set(
              world
                ? { rows: world.cells.length, columns: world.cells[0].length }
                : { rows: 20, columns: 20 },
            );
            this.parameters.reset(
              { seed: 42, randomize: response.initialization.kind === 'random', saveHistory: true },
              { emitEvent: false },
            );
          }
        },
        error: (error: unknown) => this.error.set(simulationErrorMessage(error)),
      });
  }

  /** Fills the description with a ready example and interprets it, as a user would. */
  useDescription(example: DescriptionExample) {
    if (this.busy()) return;
    this.description.setValue(example.text);
    this.interpret();
  }

  loadExample() {
    if (this.busy()) return;
    const selected = this.examples.find((example) => example.id === this.example.value);
    this.loadConfiguration(
      this.api.getExample(this.example.value),
      selected?.name ?? this.example.value,
    );
  }

  typeName(id: number) {
    return this.automaton()?.object_types.find((type) => type.id === id)?.name ?? `#${id}`;
  }

  typeColor(index: number) {
    return TYPE_COLORS[index % TYPE_COLORS.length];
  }

  readonly facts = computed(() => {
    const definition = this.automaton();
    if (!definition) return null;
    const offsets = new Set(definition.neighborhood.offsets.map(([row, col]) => `${row},${col}`));
    const count = offsets.size;
    const has = (keys: string[]) => keys.every((key) => offsets.has(key));
    const vonNeumann = ['-1,0', '1,0', '0,-1', '0,1'];
    const neighborhood =
      count === 8 && has([...vonNeumann, '-1,-1', '-1,1', '1,-1', '1,1'])
        ? 'Moore, 8 vecini'
        : count === 4 && has(vonNeumann)
          ? 'von Neumann, 4 vecini'
          : `${count} ${count === 1 ? 'vecin' : 'vecini'}`;
    const borders =
      definition.boundary.kind === 'wrap'
        ? 'circulare'
        : `fixe, „${this.typeName(definition.boundary.state.type_id)}” în afară`;
    return { neighborhood, borders };
  });

  validate() {
    if (this.busy() || this.editingGrid()) return;
    const request = this.prepareRequest();
    if (!request) return;
    this.error.set('');
    this.message.set('');
    this.validated.set(false);
    this.busy.set('validating');
    this.requestSubscription = this.api
      .prepare(request)
      .pipe(
        switchMap((prepared) => this.api.validate(prepared)),
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.busy.set(null)),
      )
      .subscribe({
        next: (response) => {
          this.validated.set(response.valid);
          this.message.set(
            response.valid ? 'Configurația este validă.' : 'Configurația nu este validă.',
          );
        },
        error: (error: unknown) => this.error.set(simulationErrorMessage(error)),
      });
  }

  run() {
    if (this.busy() || this.editingGrid()) return;
    const request = this.prepareRequest();
    if (!request) return;
    this.error.set('');
    this.message.set('');
    this.busy.set('running');
    this.requestSubscription = this.api
      .prepare(request)
      .pipe(
        switchMap((prepared) => this.api.run(prepared)),
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.busy.set(null)),
      )
      .subscribe({
        next: (response) => {
          const model = this.selectedNetwork();
          void (model && model !== this.fittingNetworks()[0]?.id
            ? this.router.navigate(['/simulations', response.id], { queryParams: { model } })
            : this.router.navigate(['/simulations', response.id]));
        },
        error: (error: unknown) => this.error.set(simulationErrorMessage(error)),
      });
  }

  generateSeed() {
    if (this.busy() || !this.automaton()) return;
    const seed = crypto.getRandomValues(new Uint32Array(1))[0];
    this.parameters.controls.seed.setValue(seed);
    this.parameters.controls.seed.markAsDirty();
  }

  changeTypeSetting(
    typeId: number,
    field: 'cell_weight' | 'agent_count' | 'agent_cell_type',
    event: Event,
  ) {
    if (this.busy()) return;
    const input = event.target as HTMLInputElement;
    const value = input.value === '' ? null : Number(input.value);
    this.initialTypes.update((types) =>
      types.map((type) => (type.type_id === typeId ? { ...type, [field]: value } : type)),
    );
    this.clearValidation();
  }

  changePropertySetting(typeId: number, name: string, field: 'minimum' | 'maximum', event: Event) {
    if (this.busy()) return;
    const input = event.target as HTMLInputElement;
    const value = input.value === '' ? null : Number(input.value);
    this.initialTypes.update((types) =>
      types.map((type) =>
        type.type_id === typeId
          ? {
              ...type,
              properties: type.properties.map((property) =>
                property.name === name ? { ...property, [field]: value } : property,
              ),
            }
          : type,
      ),
    );
    this.clearValidation();
  }

  editGridSize() {
    if (this.busy() || !this.automaton()) return;
    this.gridSize.reset(this.dimensions());
    this.error.set('');
    this.message.set('');
    this.editingGrid.set(true);
  }

  cancelGridSize() {
    if (this.busy()) return;
    this.editingGrid.set(false);
    this.error.set('');
  }

  applyGridSize() {
    const request = this.configuration();
    const world = this.fixedWorld();
    const type = this.newCellType();
    if (this.busy() || !this.automaton() || !this.editingGrid()) return;
    this.error.set('');
    if (this.gridSize.invalid) {
      this.gridSize.markAllAsTouched();
      this.error.set('Rândurile și coloanele trebuie să fie numere întregi pozitive.');
      return;
    }
    if (!this.validParameters()) return;
    const { rows, columns } = this.gridSize.getRawValue();
    if (
      world?.agents.some((agent) => agent.position.row >= rows || agent.position.col >= columns)
    ) {
      this.error.set(
        'Dimensiunea aleasă ar elimina agenți. Alege o grilă care să cuprindă pozițiile lor inițiale.',
      );
      return;
    }
    if (!this.fitsHistoryBudget(rows, columns)) return;

    if (world && type) {
      const cells = Array.from({ length: rows }, (_, row) =>
        Array.from(
          { length: columns },
          (_, col) =>
            world.cells[row]?.[col] ?? {
              type_id: type.id,
              properties: Object.fromEntries(
                Object.entries(type.properties).map(([name, property]) => [
                  name,
                  property.default_value,
                ]),
              ),
            },
        ),
      );
      const resized: World = { ...world, cells };
      if (request) {
        this.configuration.set({ ...request, initial_world: resized });
      } else {
        const response = this.readyInterpretation();
        if (response)
          this.interpretation.set({
            ...response,
            initialization: { kind: 'fixed', world: resized },
          });
      }
    }
    this.dimensions.set({ rows, columns });
    this.editingGrid.set(false);
    this.clearValidation();
    this.message.set(`Grila a fost schimbată la ${rows} × ${columns}.`);
  }

  private validParameters() {
    if (this.parameters.valid) return true;
    this.parameters.markAllAsTouched();
    this.error.set('Seed-ul trebuie să fie un număr întreg în intervalul indicat.');
    return false;
  }

  private prepareRequest(): SimulationPreparationRequest | null {
    const automaton = this.automaton();
    if (!automaton || !this.validParameters()) return null;
    const { seed, randomize } = this.parameters.getRawValue();
    try {
      const initialization =
        this.readyInterpretation()?.initialization ??
        (randomize
          ? this.initializer.plan(this.initialTypes())
          : { kind: 'fixed' as const, world: this.fixedWorld()! });
      const { rows, columns } = this.dimensions();
      if (!this.fitsHistoryBudget(rows, columns)) return null;
      return {
        automaton,
        initialization,
        rows,
        columns,
        seed,
        save_history: this.parameters.controls.saveHistory.value,
      };
    } catch (error: unknown) {
      this.error.set(simulationErrorMessage(error));
      return null;
    }
  }

  private fitsHistoryBudget(rows: number, columns: number) {
    const automaton = this.automaton();
    if (!automaton) return false;
    const maxProperties = Math.max(
      0,
      ...automaton.object_types.map((type) => Object.keys(type.properties).length),
    );
    // Limit one world before allocating it; history is generated one step at a time.
    const interpreted = this.readyInterpretation()?.initialization;
    const agentCount =
      interpreted?.kind === 'random'
        ? interpreted.agents.reduce((total, group) => total + group.count, 0)
        : interpreted?.kind === 'fixed'
          ? interpreted.world.agents.length
          : this.parameters.controls.randomize.value
            ? this.initialTypes().reduce(
                (total, type) => total + Math.max(0, type.agent_count ?? 0),
                0,
              )
            : (this.fixedWorld()?.agents.length ?? 0);
    const units = (rows * columns + agentCount) * (maxProperties + 1);
    if (units <= 100000) return true;
    this.error.set(
      'Grila depășește limita de dimensiune a simulatorului. Micșorează numărul de celule.',
    );
    return false;
  }

  private clearValidation() {
    this.validated.set(false);
    this.error.set('');
    this.message.set('');
  }

  private loadConfiguration(request: Observable<SimulationRequest>, source: string) {
    this.clearConfiguration();
    this.source.set(source);
    this.busy.set('loading');
    this.requestSubscription = request
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.busy.set(null)),
      )
      .subscribe({
        next: (configuration) => {
          this.parameters.reset(
            {
              seed: configuration.seed,
              randomize: true,
              saveHistory: configuration.save_history ?? true,
            },
            { emitEvent: false },
          );
          this.configuration.set(configuration);
          this.dimensions.set({
            rows: configuration.initial_world.cells.length,
            columns: configuration.initial_world.cells[0].length,
          });
          this.initialTypes.set(this.initializer.settings(configuration));
          this.message.set('Configurația a fost încărcată.');
        },
        error: (error: unknown) => this.error.set(simulationErrorMessage(error)),
      });
  }

  private clearConfiguration() {
    this.chosenNetwork.set(null);
    this.trainingOpen.set(false);
    this.requestSubscription?.unsubscribe();
    this.configuration.set(null);
    this.interpretation.set(null);
    this.dimensions.set({ rows: 20, columns: 20 });
    this.initialTypes.set([]);
    this.editingGrid.set(false);
    this.source.set('');
    this.validated.set(false);
    this.error.set('');
    this.message.set('');
  }
}

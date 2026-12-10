import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { catchError, finalize, map, of, startWith, switchMap } from 'rxjs';
import { AutomatonDefinition } from '../simulations/simulation.models';
import { SimulationsApi, simulationErrorMessage } from '../simulations/simulations-api';
import { NetworksApi } from './networks-api';
import { CatalogEntry, NetworkMatch } from './networks.models';
import { count, NetworkTraining } from './network-training';

@Component({
  selector: 'app-networks-page',
  imports: [NetworkTraining, ReactiveFormsModule, RouterLink],
  templateUrl: './networks-page.html',
})
export class NetworksPage {
  private readonly api = inject(NetworksApi);
  private readonly simulations = inject(SimulationsApi);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly count = count;
  readonly loading = signal(true);
  readonly error = signal('');
  readonly catalog = signal<CatalogEntry[]>([]);
  readonly pretrained = computed(() => this.catalog().filter((entry) => entry.origin !== 'user'));
  readonly trained = computed(() => this.catalog().filter((entry) => entry.origin === 'user'));
  readonly confirmingDelete = signal<string | null>(null);
  readonly deleting = signal(false);
  readonly deleteError = signal('');

  readonly training = signal(false);
  readonly description = new FormControl('', { nonNullable: true });
  readonly interpreting = signal(false);
  readonly ruleError = signal('');
  readonly automaton = signal<AutomatonDefinition | null>(null);
  readonly ruleSource = signal('');
  readonly fromSimulation = signal<number | null>(null);
  readonly match = signal<NetworkMatch | null | 'loading'>(null);
  readonly matchState = computed(() => {
    const match = this.match();
    return match === 'loading' || match === null ? null : match;
  });

  constructor() {
    toObservable(this.api.changes)
      .pipe(
        switchMap(() => this.api.catalog().pipe(map((entries) => ({ entries, error: '' })))),
        catchError((error: unknown) => of({ entries: [], error: simulationErrorMessage(error) })),
        takeUntilDestroyed(),
      )
      .subscribe(({ entries, error }) => {
        this.catalog.set(entries);
        this.error.set(error);
        this.loading.set(false);
      });
    toObservable(computed(() => [this.automaton(), this.api.changes()] as const))
      .pipe(
        switchMap(([automaton]) =>
          automaton
            ? this.api.match(automaton).pipe(
                catchError((error: unknown) => {
                  this.ruleError.set(simulationErrorMessage(error));
                  return of(null);
                }),
                startWith('loading' as const),
              )
            : of(null),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((match) => this.match.set(match));
    const simulation = this.route.snapshot.queryParamMap.get('train');
    if (simulation && /^[1-9]\d*$/.test(simulation)) this.ruleFromSimulation(simulation);
  }

  trainingFor(rule: AutomatonDefinition) {
    return this.api.isFor(rule) && (!!this.api.job() || this.api.starting());
  }

  openTraining() {
    this.training.set(true);
  }

  private ruleFromSimulation(id: string) {
    this.training.set(true);
    this.fromSimulation.set(Number(id));
    this.interpreting.set(true);
    this.simulations
      .get(id)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.interpreting.set(false)),
      )
      .subscribe({
        next: (saved) => {
          this.ruleSource.set(`simularea #${saved.id}`);
          this.automaton.set(saved.request.automaton);
        },
        error: (error: unknown) => this.ruleError.set(simulationErrorMessage(error)),
      });
  }

  interpret() {
    const text = this.description.value.trim();
    if (!text || this.interpreting()) return;
    this.ruleError.set('');
    this.automaton.set(null);
    this.interpreting.set(true);
    this.simulations
      .interpret({ description: text })
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.interpreting.set(false)),
      )
      .subscribe({
        next: (response) => {
          if (response.status === 'ready') {
            this.ruleSource.set('descriere');
            this.automaton.set(response.automaton);
          } else if (response.status === 'needs_clarification') {
            this.ruleError.set(response.questions.join(' '));
          } else {
            this.ruleError.set(response.message);
          }
        },
        error: (error: unknown) => this.ruleError.set(simulationErrorMessage(error)),
      });
  }

  askDelete(id: string) {
    this.confirmingDelete.set(id);
    this.deleteError.set('');
  }

  confirmDelete() {
    const id = this.confirmingDelete();
    if (!id || this.deleting()) return;
    this.deleting.set(true);
    this.api
      .delete(id)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.deleting.set(false)),
      )
      .subscribe({
        next: () => {
          this.confirmingDelete.set(null);
          this.catalog.update((entries) => entries.filter((entry) => entry.id !== id));
        },
        error: (error: unknown) => this.deleteError.set(simulationErrorMessage(error)),
      });
  }
}

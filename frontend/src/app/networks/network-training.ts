import { Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { romanianDe } from '../simulations/simulation-details/network-chart';
import { AutomatonDefinition } from '../simulations/simulation.models';
import { NetworksApi } from './networks-api';

export function count(value: number) {
  return new Intl.NumberFormat('ro-RO').format(value);
}

export function counted(value: number, noun: string) {
  return `${count(value)} ${romanianDe(value)}${noun}`;
}

type StepState = 'done' | 'current' | 'pending';

@Component({
  selector: 'app-network-training',
  imports: [RouterLink],
  template: `
    @let job = api.job();
    @if (!mine()) {
      <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
        <button type="button" class="button" [disabled]="busyElsewhere()" (click)="start()">
          Antrenează rețeaua
        </button>
        <span class="hint">
          {{
            busyElsewhere()
              ? 'Se antrenează deja o rețea pentru altă regulă.'
              : 'Aproximativ 2 minute, pe procesor.'
          }}
        </span>
      </div>
    } @else {
      <div class="flex flex-col gap-3 text-sm" role="status" aria-live="polite">
        <ol class="flex flex-col gap-1.5">
          @for (step of steps(); track step.label) {
            <li class="flex items-start gap-2.5">
              <span
                aria-hidden="true"
                class="mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border-2"
                [class]="
                  step.state === 'done'
                    ? 'border-accent bg-accent'
                    : step.state === 'current'
                      ? 'animate-spin border-accent border-r-transparent'
                      : 'border-line-strong'
                "
              ></span>
              <span [class.text-ink-3]="step.state === 'pending'">
                <span class="sr-only">{{ stateName[step.state] }}: </span>{{ step.label }}
              </span>
            </li>
          }
        </ol>
        @if (progress(); as share) {
          <div class="h-1.5 w-full bg-muted" aria-hidden="true">
            <div class="h-full bg-accent" [style.width.%]="share * 100"></div>
          </div>
        }
        @if (job?.status === 'done') {
          <p class="font-medium">
            Rețeaua „{{ job!.name }}” e gata: {{ resultText() }}. O găsești în
            <a routerLink="/networks" class="text-accent hover:underline">catalog</a>, la „Antrenate
            de tine”.
          </p>
        } @else if (job?.status === 'cancelled' || job?.status === 'failed' || api.jobError()) {
          <p class="text-danger" role="alert">{{ api.jobError() || job?.error }}</p>
        }
        <div class="flex flex-wrap items-center gap-2.5">
          @if (running()) {
            <button type="button" class="button" (click)="api.cancel()">Anulează</button>
            <span class="hint">Poți porni simularea fără să aștepți; antrenarea continuă.</span>
          } @else if (job?.status !== 'done') {
            <button type="button" class="button" (click)="start()">Încearcă din nou</button>
          }
        </div>
      </div>
    }
  `,
})
export class NetworkTraining {
  protected readonly api = inject(NetworksApi);
  readonly automaton = input.required<AutomatonDefinition>();
  readonly name = input<string | null>(null);

  protected readonly stateName: Record<StepState, string> = {
    done: 'gata',
    current: 'în lucru',
    pending: 'urmează',
  };

  protected readonly mine = computed(
    () =>
      this.api.isFor(this.automaton()) &&
      (this.api.starting() || !!this.api.job() || !!this.api.jobError()),
  );
  protected readonly running = computed(
    () => this.api.starting() || this.api.job()?.status === 'running',
  );
  protected readonly busyElsewhere = computed(
    () =>
      !this.api.isFor(this.automaton()) &&
      (this.api.starting() || this.api.job()?.status === 'running'),
  );

  protected readonly steps = computed(() => {
    const job = this.api.job();
    const phase = this.api.starting() ? 'making' : (job?.phase ?? 'making');
    const order = ['making', 'data', 'training', 'verification', 'done'];
    const at = order.indexOf(phase);
    const state = (from: number, to: number): StepState =>
      at > to || job?.status === 'done' ? 'done' : at >= from ? 'current' : 'pending';
    const simulations = job?.simulations ?? 400;
    const pairs = job?.pairs;
    const neighborhoods = job?.neighborhoods;
    return [
      {
        label:
          pairs === undefined
            ? 'Date din simulator: se rulează ' + counted(simulations, 'simulări') + '…'
            : `Date din simulator: ${counted(simulations, 'simulări')}, ${counted(pairs, 'perechi')}`,
        state: state(0, 1),
      },
      {
        label:
          job?.epoch && neighborhoods
            ? `Antrenare: epoca ${job.epoch} din ${job.epochs} · pe validare, ${count(job.correct ?? 0)} din ${count(neighborhoods)} vecinătăți corecte`
            : 'Antrenare, epocă cu epocă',
        state: state(2, 2),
      },
      {
        label: neighborhoods
          ? `Verificare pe toate cele ${counted(neighborhoods, 'vecinătăți')}`
          : 'Verificare pe toate vecinătățile',
        state: state(3, 3),
      },
    ];
  });

  protected readonly progress = computed(() => {
    const job = this.api.job();
    if (!job || job.status !== 'running' || !job.epoch || !job.epochs) return null;
    return job.epoch / job.epochs;
  });

  protected readonly resultText = computed(() => {
    const job = this.api.job();
    if (!job) return '';
    return `${count(job.correct ?? 0)} din ${counted(job.neighborhoods, 'vecinătăți')} corecte, în ${count(Math.round(job.seconds ?? 0))} s`;
  });

  start() {
    if (this.busyElsewhere() || this.running()) return;
    this.api
      .train(this.automaton(), this.name() ?? undefined)
      .subscribe({ error: () => undefined });
  }
}

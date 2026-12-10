import { HttpClient } from '@angular/common/http';
import { inject, Injectable, signal } from '@angular/core';
import { finalize, map, tap } from 'rxjs';
import { AutomatonDefinition } from '../simulations/simulation.models';
import { simulationErrorMessage } from '../simulations/simulations-api';
import { CatalogEntry, NetworkMatch, TrainingJob } from './networks.models';

const POLL_MS = 1000;

@Injectable({ providedIn: 'root' })
export class NetworksApi {
  private readonly http = inject(HttpClient);
  private readonly url = '/api/networks';
  private timer?: ReturnType<typeof setTimeout>;

  readonly job = signal<TrainingJob | null>(null);
  readonly jobRule = signal<string | null>(null);
  readonly starting = signal(false);
  readonly jobError = signal('');
  readonly changes = signal(0);

  catalog() {
    return this.http
      .get<{ networks: CatalogEntry[] }>(this.url)
      .pipe(map((response) => response.networks));
  }

  match(automaton: AutomatonDefinition) {
    return this.http.post<NetworkMatch>(`${this.url}/match`, { automaton });
  }

  delete(id: string) {
    return this.http.delete<{ deleted: string }>(`${this.url}/${encodeURIComponent(id)}`).pipe(
      tap(() => {
        if (this.job()?.network === id) this.dismiss();
        this.changes.update((value) => value + 1);
      }),
    );
  }

  isFor(automaton: AutomatonDefinition | null) {
    return !!automaton && this.jobRule() === ruleKey(automaton);
  }

  train(automaton: AutomatonDefinition, name?: string) {
    clearTimeout(this.timer);
    this.job.set(null);
    this.jobError.set('');
    this.jobRule.set(ruleKey(automaton));
    this.starting.set(true);
    return this.http
      .post<TrainingJob>(`${this.url}/train`, { automaton, name: name ?? automaton.name })
      .pipe(
        tap({
          next: (job) => {
            this.job.set(job);
            this.follow(job.id);
          },
          error: (error: unknown) => this.jobError.set(simulationErrorMessage(error)),
        }),
        finalize(() => this.starting.set(false)),
      );
  }

  cancel() {
    const job = this.job();
    if (!job || job.status !== 'running') return;
    this.http.delete<TrainingJob>(`${this.url}/jobs/${encodeURIComponent(job.id)}`).subscribe({
      next: (answer) => this.job.set(answer),
      error: (error: unknown) => this.jobError.set(simulationErrorMessage(error)),
    });
  }

  dismiss() {
    if (this.job()?.status === 'running' || this.starting()) return;
    this.job.set(null);
    this.jobRule.set(null);
    this.jobError.set('');
  }

  private follow(id: string) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.http.get<TrainingJob>(`${this.url}/jobs/${encodeURIComponent(id)}`).subscribe({
        next: (job) => {
          if (this.job()?.id !== id) return;
          this.job.set(job);
          if (job.status === 'running') this.follow(id);
          else if (job.status === 'done') this.changes.update((value) => value + 1);
        },
        error: (error: unknown) => {
          if (this.job()?.id !== id) return;
          this.jobError.set(simulationErrorMessage(error));
        },
      });
    }, POLL_MS);
  }
}

function ruleKey(automaton: AutomatonDefinition) {
  return JSON.stringify(automaton);
}

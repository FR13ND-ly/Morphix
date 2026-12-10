import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { vi } from 'vitest';
import { NetworksApi } from './networks-api';
import { job, RULE } from './networks-testing';

describe('NetworksApi', () => {
  let api: NetworksApi;
  let http: HttpTestingController;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(NetworksApi);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
    vi.useRealTimers();
  });

  it('reads the catalog and asks which network follows a rule', () => {
    let names: string[] = [];
    api.catalog().subscribe((entries) => (names = entries.map((entry) => entry.name)));
    http.expectOne('/api/networks').flush({
      networks: [
        {
          id: 'life-like',
          name: 'Universală B/S',
          kind: 'life-like',
          origin: 'pretrained',
          missing: false,
        },
      ],
    });
    expect(names).toEqual(['Universală B/S']);
    api.match(RULE).subscribe();
    const match = http.expectOne('/api/networks/match');
    expect(match.request.method).toBe('POST');
    expect(match.request.body).toEqual({ automaton: RULE });
    match.flush({
      network: null,
      rule: null,
      rule_bits: null,
      reason: 'nimic',
      trainable: true,
      table: null,
      networks: [],
    });
  });

  it('follows a training until it ends, then tells pages the catalog changed', () => {
    api.train(RULE).subscribe();
    expect(api.starting()).toBe(true);
    expect(api.isFor(RULE)).toBe(true);
    expect(api.isFor({ ...RULE, name: 'Altul' })).toBe(false);
    const start = http.expectOne('/api/networks/train');
    expect(start.request.body).toEqual({ automaton: RULE, name: 'Ciclic' });
    start.flush(job());
    expect(api.starting()).toBe(false);

    vi.advanceTimersByTime(1000);
    http
      .expectOne('/api/networks/jobs/abc')
      .flush(job({ phase: 'training', epoch: 2, epochs: 40, correct: 15000, pairs: 4000 }));
    expect(api.job()?.epoch).toBe(2);
    expect(api.changes()).toBe(0);

    vi.advanceTimersByTime(1000);
    http.expectOne('/api/networks/jobs/abc').flush(
      job({
        status: 'done',
        phase: 'done',
        network: 'ciclic-ecdbd3',
        correct: 19683,
        exact: true,
      }),
    );
    expect(api.changes()).toBe(1);
    vi.advanceTimersByTime(5000);
    http.expectNone('/api/networks/jobs/abc');

    api.delete('ciclic-ecdbd3').subscribe();
    http.expectOne('/api/networks/ciclic-ecdbd3').flush({ deleted: 'ciclic-ecdbd3' });
    expect(api.job()).toBeNull();
    expect(api.changes()).toBe(2);
  });

  it('cancels a running training and shows why one could not start', () => {
    api.train(RULE).subscribe();
    http.expectOne('/api/networks/train').flush(job());
    api.cancel();
    const cancel = http.expectOne('/api/networks/jobs/abc');
    expect(cancel.request.method).toBe('DELETE');
    cancel.flush(job({ status: 'cancelled', error: 'Antrenarea a fost anulată.' }));
    vi.advanceTimersByTime(1000);
    http
      .expectOne('/api/networks/jobs/abc')
      .flush(job({ status: 'cancelled', error: 'Antrenarea a fost anulată.' }));
    expect(api.job()?.status).toBe('cancelled');

    api.dismiss();
    expect(api.job()).toBeNull();
    api.train(RULE).subscribe({ error: () => undefined });
    http
      .expectOne('/api/networks/train')
      .flush(
        { error: 'Regula are deja o rețea: Ciclic.' },
        { status: 409, statusText: 'Conflict' },
      );
    expect(api.jobError()).toBe('Regula are deja o rețea: Ciclic.');
    expect(api.starting()).toBe(false);
  });
});

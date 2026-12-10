import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { vi } from 'vitest';
import { CatalogEntry } from './networks.models';
import { NetworksPage } from './networks-page';
import { job, RULE } from './networks-testing';

const CATALOG: CatalogEntry[] = [
  {
    id: 'life-like',
    name: 'Universală B/S',
    kind: 'life-like',
    origin: 'pretrained',
    missing: false,
    tag: 'universală',
    rules: '2 tipuri, Moore',
    parameters: 7169,
    comparison: 'celulă cu celulă',
    verified: 'toate cele 262.144 de reguli',
    examples: ['Game of Life', 'HighLife'],
  },
  {
    id: 'ciclic-ecdbd3',
    name: 'Ciclic',
    kind: 'table',
    origin: 'user',
    missing: false,
    rules: '3 stări, Moore',
    parameters: 6147,
    comparison: 'celulă cu celulă',
    verified: 'toate cele 19.683 de vecinătăți',
    trained_at: '2026-12-10',
  },
];

const NO_MATCH = {
  network: null,
  rule: null,
  rule_bits: null,
  reason: 'Nicio rețea din catalog nu se potrivește acestei reguli.',
  trainable: true,
  table: '3 tipuri · 1 vecin · 27 de vecinătăți',
  networks: [],
};

describe('NetworksPage', () => {
  let fixture: ComponentFixture<NetworksPage>;
  let component: NetworksPage;
  let http: HttpTestingController;

  function create(query: Record<string, string> = {}) {
    TestBed.configureTestingModule({
      imports: [NetworksPage],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    });
    const route = TestBed.inject(ActivatedRoute);
    vi.spyOn(route, 'snapshot', 'get').mockReturnValue({
      ...route.snapshot,
      queryParamMap: convertToParamMap(query),
    } as typeof route.snapshot);
    fixture = TestBed.createComponent(NetworksPage);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
  }

  afterEach(() => {
    fixture.destroy();
    http.verify();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('lists the pretrained networks and those trained here, which can be deleted', () => {
    create();
    http.expectOne('/api/networks').flush({ networks: CATALOG });
    fixture.detectChanges();
    const tables: HTMLTableElement[] = [...fixture.nativeElement.querySelectorAll('table')];
    expect([...tables[0].querySelectorAll('th')].map((th) => th.textContent!.trim())).toEqual([
      'Rețea',
      'Pentru ce reguli',
      'Parametri',
      'Comparația',
      'Verificată pe',
      'Descrieri gata',
    ]);
    expect(tables[0].textContent).toContain('7.169');
    expect(tables[0].textContent).toContain('Game of Life, HighLife');
    expect(tables[1].textContent).toContain('antrenată pe 2026-12-10');
    expect(fixture.nativeElement.textContent).toContain('Agenții (ecosistemul) nu pot fi învățați');

    component.askDelete('ciclic-ecdbd3');
    fixture.detectChanges();
    component.confirmDelete();
    http.expectOne('/api/networks/ciclic-ecdbd3').flush({ deleted: 'ciclic-ecdbd3' });
    TestBed.tick();
    http.expectOne('/api/networks').flush({ networks: CATALOG.slice(0, 1) });
    fixture.detectChanges();
    expect(component.trained()).toEqual([]);
    expect(fixture.nativeElement.textContent).toContain('Încă nicio rețea');
  });

  it('trains a network for the rule of a simulation and shows each step', () => {
    vi.useFakeTimers();
    create({ train: '22' });
    http.expectOne('/api/networks').flush({ networks: CATALOG });
    http.expectOne('/api/simulations/22').flush({
      id: 22,
      created_at: '2026-12-10T00:00:00Z',
      request: {
        automaton: RULE,
        initial_world: { cells: [[{ type_id: 0, properties: {} }]], agents: [] },
        generations: 1,
        seed: 1,
        save_history: true,
      },
      history: [],
    });
    fixture.detectChanges();
    http.expectOne('/api/networks/match').flush(NO_MATCH);
    fixture.detectChanges();
    const text = () => fixture.nativeElement.textContent as string;
    expect(text()).toContain('din simularea #22');
    expect(text()).toContain('Tabelul regulii: 3 tipuri · 1 vecin · 27 de vecinătăți.');
    expect(fixture.nativeElement.querySelector('textarea')).toBeNull();

    const button: HTMLButtonElement = [...fixture.nativeElement.querySelectorAll('button')].find(
      (element: HTMLButtonElement) => element.textContent!.includes('Antrenează rețeaua'),
    );
    button.click();
    fixture.detectChanges();
    expect(text()).toContain('Date din simulator: se rulează 400 de simulări…');
    http.expectOne('/api/networks/train').flush(job());
    vi.advanceTimersByTime(1000);
    http
      .expectOne('/api/networks/jobs/abc')
      .flush(job({ phase: 'training', pairs: 4000, epoch: 3, epochs: 40, correct: 18000 }));
    fixture.detectChanges();
    expect(text()).toContain('Date din simulator: 400 de simulări, 4.000 de perechi');
    expect(text()).toContain('epoca 3 din 40 · pe validare, 18.000 din 19.683 vecinătăți corecte');
    expect(text()).toContain('Anulează');

    vi.advanceTimersByTime(1000);
    http.expectOne('/api/networks/jobs/abc').flush(
      job({
        status: 'done',
        phase: 'done',
        pairs: 4000,
        epoch: 4,
        epochs: 40,
        correct: 19683,
        seconds: 3,
        network: 'ciclic-ecdbd3',
      }),
    );
    TestBed.tick();
    http.expectOne('/api/networks').flush({ networks: CATALOG });
    http.expectOne('/api/networks/match').flush({
      ...NO_MATCH,
      network: { id: 'ciclic-ecdbd3', name: 'Ciclic', fits: true, reason: null },
    });
    fixture.detectChanges();
    expect(text()).toContain(
      'Rețeaua „Ciclic” e gata: 19.683 din 19.683 de vecinătăți corecte, în 3 s.',
    );
    expect(fixture.nativeElement.querySelector('a[href="/simulations/22"]')).not.toBeNull();
  });

  it('says when the rule already has a network and still offers to train another', () => {
    create();
    http.expectOne('/api/networks').flush({ networks: CATALOG });
    component.openTraining();
    fixture.detectChanges();
    component.description.setValue('Tipuri: s0, s1, s2');
    component.interpret();
    http.expectOne('/api/automata/interpret').flush({
      status: 'ready',
      automaton: RULE,
      initialization: { kind: 'random', cells: [], agents: [] },
      summary: '',
    });
    fixture.detectChanges();
    http.expectOne('/api/networks/match').flush({
      ...NO_MATCH,
      network: { id: 'ciclic-ecdbd3', name: 'Ciclic', fits: true, reason: null },
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Regula are deja o rețea: Ciclic.');
    expect(fixture.nativeElement.textContent).toContain('Poți antrena încă una');
    expect(fixture.nativeElement.querySelector('app-network-training')).not.toBeNull();
  });
});

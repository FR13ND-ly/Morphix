import { TestBed } from '@angular/core/testing';
import { WorldInitializer } from './world-initializer';
import { SimulationRequest } from './simulation.models';

describe('WorldInitializer', () => {
  let service: WorldInitializer;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    service = TestBed.inject(WorldInitializer);
  });

  function request(): SimulationRequest {
    return {
      automaton: {
        name: 'Model generic',
        object_types: [
          { id: 10, name: 'Teren', properties: {} },
          { id: 20, name: 'Alt teren', properties: {} },
          {
            id: 30,
            name: 'Agent',
            properties: {
              energy: { default_value: 8, min_value: 0, max_value: 100, integer_only: true },
            },
          },
        ],
        neighborhood: { offsets: [[0, 1]] },
        boundary: { kind: 'wrap' },
        rules: [],
      },
      initial_world: {
        cells: Array.from({ length: 4 }, (_, row) =>
          Array.from({ length: 5 }, (_, col) => ({
            type_id: row === 0 && col < 3 ? 20 : 10,
            properties: {},
          })),
        ),
        agents: [
          {
            id: 99,
            position: { row: 2, col: 2 },
            state: { type_id: 30, properties: { energy: 5 } },
          },
        ],
      },
      seed: 42,
      generations: 0,
      save_history: true,
    };
  }

  it('derives weights, agent counts, terrain and property ranges from arbitrary declared IDs', () => {
    const settings = service.settings(request());
    expect(settings.map((type) => type.cell_weight)).toEqual([85, 15, 0]);
    expect(settings.map((type) => type.agent_count)).toEqual([0, 0, 1]);
    expect(settings[2].agent_cell_type).toBe(10);
    expect(settings[2].properties[0].minimum).toBe(5);
    expect(settings[2].properties[0].maximum).toBe(5);
  });

  it('builds initialization instructions without changing the source or sharing editable ranges', () => {
    const source = request();
    const snapshot = structuredClone(source);
    const settings = service.settings(source);
    const initialization = service.plan(settings);
    expect(initialization).toEqual({
      kind: 'random',
      cells: [
        { type_id: 10, weight: 85, properties: {} },
        { type_id: 20, weight: 15, properties: {} },
      ],
      agents: [
        { type_id: 30, count: 1, cell_type: 10, properties: { energy: { min: 5, max: 5 } } },
      ],
    });
    settings[2].properties[0].minimum = 9;
    expect(initialization).toMatchObject({
      agents: [{ properties: { energy: { min: 5, max: 5 } } }],
    });
    expect(source).toEqual(snapshot);
  });

  it('preserves relative weights and omits inactive cell and agent groups', () => {
    const settings = service.settings(request());
    settings[0].cell_weight = 7;
    settings[1].cell_weight = 3;
    settings[2].agent_count = 0;
    settings[2].properties[0].minimum = null;
    expect(service.plan(settings)).toEqual({
      kind: 'random',
      cells: [
        { type_id: 10, weight: 7, properties: {} },
        { type_id: 20, weight: 3, properties: {} },
      ],
      agents: [],
    });
    settings[0].cell_weight = 0;
    settings[1].cell_weight = 100;
    expect(service.plan(settings)).toEqual({
      kind: 'random',
      cells: [{ type_id: 20, weight: 100, properties: {} }],
      agents: [],
    });
  });

  it('offers unused declared types with their default property values', () => {
    const source = request();
    source.initial_world.agents = [];
    const settings = service.settings(source);
    settings.forEach((type) => (type.cell_weight = type.type_id === 30 ? 100 : 0));
    expect(service.plan(settings)).toEqual({
      kind: 'random',
      cells: [{ type_id: 30, weight: 100, properties: { energy: { min: 8, max: 8 } } }],
      agents: [],
    });
  });

  it('converts decimal and integer property bounds without generating their values', () => {
    const source = request();
    source.automaton.object_types[0].properties = {
      heat: { default_value: 0, min_value: -100, max_value: 100, integer_only: false },
      grains: { default_value: 0, min_value: -10, max_value: 10, integer_only: true },
    };
    source.initial_world.cells.forEach((row) =>
      row.forEach((cell) => {
        if (cell.type_id === 10) cell.properties = { heat: 0, grains: 0 };
      }),
    );
    const settings = service.settings(source);
    settings[0].properties[0].minimum = -2.5;
    settings[0].properties[0].maximum = 3.5;
    settings[0].properties[1].minimum = -3;
    settings[0].properties[1].maximum = 3;
    expect(service.plan(settings)).toMatchObject({
      cells: [
        { type_id: 10, properties: { heat: { min: -2.5, max: 3.5 }, grains: { min: -3, max: 3 } } },
        {},
      ],
    });
    settings[0].properties[0].minimum = 1.25;
    settings[0].properties[0].maximum = 1.25;
    expect(service.plan(settings)).toMatchObject({
      cells: [{ properties: { heat: { min: 1.25, max: 1.25 } } }, {}],
    });
  });

  it('describes agent counts and terrain without allocating positions or IDs', () => {
    const settings = service.settings(request());
    settings[1].agent_count = 2;
    settings[2].agent_count = 3;
    expect(service.plan(settings)).toMatchObject({
      agents: [
        { type_id: 20, count: 2, cell_type: null, properties: {} },
        { type_id: 30, count: 3, cell_type: 10, properties: { energy: { min: 5, max: 5 } } },
      ],
    });
  });

  it('preserves arbitrary property names when serializing the initialization plan', () => {
    const source = request();
    source.automaton.object_types[2].properties = Object.fromEntries([
      ['__proto__', { default_value: 8, min_value: 0, max_value: 100, integer_only: true }],
    ]);
    source.initial_world.agents[0].state.properties = Object.fromEntries([['__proto__', 5]]);
    const settings = service.settings(source);
    settings[2].properties[0].maximum = 9;
    const serialized = JSON.parse(JSON.stringify(service.plan(settings)));
    expect(Object.hasOwn(serialized.agents[0].properties, '__proto__')).toBe(true);
    expect(serialized.agents[0].properties['__proto__']).toEqual({ min: 5, max: 9 });
  });

  it('rejects invalid weights, counts, terrain and property ranges before sending them', () => {
    let settings = service.settings(request());
    settings.forEach((type) => (type.cell_weight = 0));
    expect(() => service.plan(settings)).toThrow('Cel puțin un tip');
    for (const weight of [-1, 101, null, NaN, Infinity]) {
      settings = service.settings(request());
      settings[0].cell_weight = weight;
      expect(() => service.plan(settings)).toThrow('Ponderea');
    }
    for (const count of [-1, 0.5, null, NaN, Number.MAX_SAFE_INTEGER + 1]) {
      settings = service.settings(request());
      settings[2].agent_count = count;
      expect(() => service.plan(settings)).toThrow('întreg');
    }
    for (const [minimum, maximum] of [
      [8, 3],
      [-1, 3],
      [0, 101],
      [NaN, 3],
      [0, Infinity],
      [null, 3],
    ]) {
      settings = service.settings(request());
      settings[2].properties[0].minimum = minimum;
      settings[2].properties[0].maximum = maximum;
      expect(() => service.plan(settings)).toThrow('Interval invalid');
    }
    settings = service.settings(request());
    settings[2].properties[0].minimum = 0.5;
    expect(() => service.plan(settings)).toThrow('întregi');
    settings = service.settings(request());
    settings[2].agent_cell_type = 99;
    expect(() => service.plan(settings)).toThrow('Tipul de teren');
  });
});

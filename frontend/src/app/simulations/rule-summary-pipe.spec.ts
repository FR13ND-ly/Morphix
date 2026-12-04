import { RuleSummaryPipe } from './rule-summary-pipe';
import { ObjectType, Rule } from './simulation.models';

describe('RuleSummaryPipe', () => {
  const pipe = new RuleSummaryPipe();
  const types: ObjectType[] = [
    { id: 0, name: 'Gol', properties: {} },
    { id: 2, name: 'Iepure', properties: {} },
    { id: 3, name: 'Vulpe', properties: {} },
  ];
  const rule: Rule = {
    target: 'cell',
    condition: { kind: 'always' },
    probability: 1,
    actions: [{ kind: 'set_type', type_id: 0 }],
  };

  it('shows targets, type names, neighborhood counts and numeric probabilities', () => {
    const result = pipe.transform(
      {
        ...rule,
        probability: 0.2,
        condition: {
          kind: 'all',
          args: [
            { kind: 'type_is', args: 0 },
            {
              kind: 'compare',
              args: {
                left: { kind: 'count_neighbors', args: { type_id: 2 } },
                operator: { kind: 'equal' },
                right: { kind: 'constant', args: 3 },
              },
            },
          ],
        },
      },
      types,
    );
    expect(result).toContain('Celulă');
    expect(result).toContain('tipul este „Gol”');
    expect(result).toContain('numărul celulelor vecine de tip „Iepure” = 3');
    expect(result).toContain('Probabilitate: 20%');
    expect(result).toContain('schimbă tipul în „Gol”');
  });

  it('describes captures, movement and property updates without promising conflict-free success', () => {
    const result = pipe.transform(
      {
        ...rule,
        target: 'agent',
        actions: [
          { kind: 'remove_neighbor_agent', type_id: 2, selection: 'random' },
          { kind: 'move_to_removed_neighbor' },
          {
            kind: 'set_property',
            property: 'energy',
            value: {
              kind: 'add',
              args: [
                { kind: 'property', args: 'energy' },
                { kind: 'constant', args: 5 },
              ],
            },
          },
        ],
      },
      types,
    );
    expect(result).toContain('Agent');
    expect(result).toContain('încearcă eliminarea unui agent vecin de tip „Iepure”');
    expect(result).toContain('cere mutarea în poziția agentului capturat');
    expect(result).toContain('setează „energy” la („energy” + 5)');
  });

  it('shows dynamic probabilities and nested boolean and arithmetic expressions', () => {
    const result = pipe.transform(
      {
        ...rule,
        condition: {
          kind: 'not',
          args: {
            kind: 'any',
            args: [
              { kind: 'cell_type_is', args: 0 },
              { kind: 'neighbor_type_is', args: { type_id: 2, offset: [0, 1] } },
            ],
          },
        },
        probability: {
          kind: 'subtract',
          args: [
            { kind: 'constant', args: 1 },
            {
              kind: 'power',
              args: [
                { kind: 'constant', args: 0.75 },
                { kind: 'count_neighbor_agents', args: { type_id: 2 } },
              ],
            },
          ],
        },
      },
      types,
    );
    expect(result).toContain('nu (');
    expect(result).toContain('sau');
    expect(result).toContain('vecinul (0, 1)');
    expect(result).toContain(
      'Probabilitate: (1 − (0.75 ^ numărul agenților vecini de tip „Iepure”))',
    );
  });

  it('describes numeric cell contributions, terrain and spawning options', () => {
    const result = pipe.transform(
      {
        ...rule,
        target: 'agent',
        actions: [
          { kind: 'set_cell_type', type_id: 0 },
          {
            kind: 'set_cell_property',
            property: 'heat',
            value: {
              kind: 'divide',
              args: [
                { kind: 'sum_neighbors', args: { property: 'heat' } },
                { kind: 'constant', args: 5 },
              ],
            },
          },
          {
            kind: 'add_neighbor_property',
            offset: [-1, 0],
            property: 'heat',
            value: { kind: 'neighbor_property', args: { offset: [0, 1], property: 'heat' } },
          },
          {
            kind: 'move_to_free_neighbor',
            selection: 'first',
            cell_type: 0,
            offsets: [
              [0, 1],
              [1, 0],
            ],
          },
          {
            kind: 'spawn_agent',
            type_id: 2,
            row_offset: { kind: 'constant', args: 0 },
            col_offset: { kind: 'constant', args: 1 },
            properties: { energy: { kind: 'constant', args: 4 } },
          },
        ],
      },
      types,
    );
    expect(result).toContain('schimbă celula curentă în „Gol”');
    expect(result).toContain('(suma „heat” din celulele vecine / 5)');
    expect(result).toContain('vecinului (-1, 0)');
    expect(result).toContain('dintre (0, 1), (1, 0)');
    expect(result).toContain('încearcă crearea unui agent');
    expect(result).toContain('„energy” = 4');
  });

  it('keeps small probabilities visible and handles empty boolean groups', () => {
    expect(pipe.transform({ ...rule, probability: 1e-12 }, types)).toContain('1e-10%');
    expect(pipe.transform({ ...rule, condition: { kind: 'all', args: [] } }, types)).toContain(
      'la fiecare pas',
    );
    expect(pipe.transform({ ...rule, condition: { kind: 'any', args: [] } }, types)).toContain(
      'niciodată',
    );
  });
});

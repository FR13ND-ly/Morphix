import { Pipe, PipeTransform } from '@angular/core';
import {
  Action,
  Comparison,
  Condition,
  Expression,
  ObjectType,
  Offset,
  Rule,
} from './simulation.models';

export interface RuleParts {
  target: 'Celulă' | 'Agent';
  always: boolean;
  condition: string;
  chance: string;
  actions: string[];
}

@Pipe({
  name: 'ruleSummary',
})
export class RuleSummaryPipe implements PipeTransform {
  transform(rule: Rule, types: ObjectType[]): string {
    const target = rule.target === 'cell' ? 'Celulă' : 'Agent';
    return `${target}: ${this.condition(rule.condition, types)}. Probabilitate: ${this.chance(rule, types)}. Acțiuni: ${rule.actions.map((action) => this.action(action, types)).join('; ')}.`;
  }

  parts(rule: Rule, types: ObjectType[]): RuleParts {
    const condition = rule.condition;
    const always =
      condition.kind === 'always' || (condition.kind === 'all' && condition.args.length === 0);
    const text =
      (condition.kind === 'all' || condition.kind === 'any') && condition.args.length > 0
        ? condition.args
            .map((child) => this.condition(child, types))
            .join(condition.kind === 'all' ? ' și ' : ' sau ')
        : this.condition(condition, types);
    return {
      target: rule.target === 'cell' ? 'Celulă' : 'Agent',
      always,
      condition: always ? 'la fiecare pas' : text,
      chance: this.chance(rule, types),
      actions: rule.actions.map((action) => this.action(action, types)),
    };
  }

  private chance(rule: Rule, types: ObjectType[]) {
    const probability =
      typeof rule.probability === 'number'
        ? rule.probability
        : rule.probability.kind === 'constant'
          ? rule.probability.args
          : null;
    return probability === null
      ? this.expression(rule.probability as Expression, types)
      : `${Number((probability * 100).toPrecision(12))}%`;
  }

  private typeName(id: number, types: ObjectType[]) {
    return `„${types.find((type) => type.id === id)?.name ?? '#' + id}”`;
  }

  private offset(offset: Offset) {
    return `(${offset[0]}, ${offset[1]})`;
  }

  private condition(condition: Condition, types: ObjectType[]): string {
    switch (condition.kind) {
      case 'always':
        return 'la fiecare pas';
      case 'type_is':
        return `tipul este ${this.typeName(condition.args, types)}`;
      case 'cell_type_is':
        return `celula curentă are tipul ${this.typeName(condition.args, types)}`;
      case 'neighbor_type_is':
        return `vecinul ${this.offset(condition.args.offset)} are tipul ${this.typeName(condition.args.type_id, types)}`;
      case 'compare':
        return `${this.expression(condition.args.left, types)} ${this.comparison(condition.args.operator)} ${this.expression(condition.args.right, types)}`;
      case 'all':
        if (condition.args.length === 0) return 'la fiecare pas';
        return '(' + condition.args.map((child) => this.condition(child, types)).join(' și ') + ')';
      case 'any':
        if (condition.args.length === 0) return 'niciodată';
        return (
          '(' + condition.args.map((child) => this.condition(child, types)).join(' sau ') + ')'
        );
      case 'not':
        return `nu (${this.condition(condition.args, types)})`;
    }
  }

  private comparison(comparison: Comparison): string {
    switch (comparison.kind) {
      case 'equal':
        return '=';
      case 'not_equal':
        return '≠';
      case 'less':
        return '<';
      case 'less_or_equal':
        return '≤';
      case 'greater':
        return '>';
      case 'greater_or_equal':
        return '≥';
      case 'approximately_equal':
        return `≈ (toleranță ${comparison.tolerance})`;
    }
  }

  private expression(expression: Expression, types: ObjectType[]): string {
    switch (expression.kind) {
      case 'constant':
        return String(expression.args);
      case 'property':
        return `„${expression.args}”`;
      case 'cell_property':
        return `„${expression.args}” a celulei curente`;
      case 'neighbor_property':
        return `„${expression.args.property}” a vecinului ${this.offset(expression.args.offset)}`;
      case 'count_neighbors':
        return `numărul celulelor vecine de tip ${this.typeName(expression.args.type_id, types)}`;
      case 'count_neighbor_agents':
        return `numărul agenților vecini de tip ${this.typeName(expression.args.type_id, types)}`;
      case 'sum_neighbors':
        return `suma „${expression.args.property}” din celulele vecine`;
      case 'sum_neighbor_agents':
        return `suma „${expression.args.property}” a agenților vecini de tip ${this.typeName(expression.args.type_id, types)}`;
      case 'add':
      case 'subtract':
      case 'multiply':
      case 'divide':
      case 'power': {
        const operators = { add: '+', subtract: '−', multiply: '×', divide: '/', power: '^' };
        return `(${this.expression(expression.args[0], types)} ${operators[expression.kind]} ${this.expression(expression.args[1], types)})`;
      }
    }
  }

  private action(action: Action, types: ObjectType[]): string {
    const expr = (value: Expression) => this.expression(value, types);
    switch (action.kind) {
      case 'set_type':
        return `schimbă tipul în ${this.typeName(action.type_id, types)}`;
      case 'set_property':
        return `setează „${action.property}” la ${expr(action.value)}`;
      case 'set_cell_type':
        return `schimbă celula curentă în ${this.typeName(action.type_id, types)}`;
      case 'set_cell_property':
        return `setează „${action.property}” a celulei curente la ${expr(action.value)}`;
      case 'add_neighbor_property':
        return `adaugă ${expr(action.value)} la „${action.property}” a vecinului ${this.offset(action.offset)}`;
      case 'move':
        return `cere deplasarea cu (${expr(action.row_offset)}, ${expr(action.col_offset)})`;
      case 'move_to_free_neighbor':
      case 'move_to_free_cell': {
        const where =
          action.kind === 'move_to_free_neighbor'
            ? 'într-un vecin liber'
            : 'într-o celulă liberă din grilă';
        const selection = action.selection === 'random' ? 'aleatoriu' : 'primul loc eligibil';
        const terrain =
          action.cell_type == null ? '' : `, de tip ${this.typeName(action.cell_type, types)}`;
        const offsets =
          action.kind === 'move_to_free_neighbor' && action.offsets
            ? `, dintre ${action.offsets.map((offset) => this.offset(offset)).join(', ')}`
            : '';
        return `cere mutarea ${where} (${selection})${terrain}${offsets}`;
      }
      case 'remove_agent':
        return 'agentul dispare';
      case 'remove_neighbor_agent':
        return `încearcă eliminarea unui agent vecin de tip ${this.typeName(action.type_id, types)} (${action.selection === 'random' ? 'ales aleatoriu' : 'primul eligibil'})`;
      case 'move_to_removed_neighbor':
        return 'cere mutarea în poziția agentului capturat';
      case 'spawn_agent': {
        const properties = Object.entries(action.properties ?? {})
          .map(([name, value]) => `„${name}” = ${expr(value)}`)
          .join(', ');
        return `încearcă crearea unui agent de tip ${this.typeName(action.type_id, types)} la (${expr(action.row_offset)}, ${expr(action.col_offset)})${properties ? ', cu ' + properties : ''}`;
      }
    }
  }
}

@Pipe({
  name: 'ruleParts',
})
export class RulePartsPipe implements PipeTransform {
  private readonly summary = new RuleSummaryPipe();

  transform(rule: Rule, types: ObjectType[]): RuleParts {
    return this.summary.parts(rule, types);
  }
}

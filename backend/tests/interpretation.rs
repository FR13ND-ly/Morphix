use backend::models::{
    automaton::AutomatonDefinition,
    interpretation::{Initialization, InterpretationRequest, InterpretationResponse},
    simulation::SimulationRequest,
};
use serde_json::{Value, json};

fn automaton() -> AutomatonDefinition {
    serde_json::from_value(json!({
        "name": "Initialization test",
        "object_types": [
            {"id": 0, "name": "empty", "properties": {}},
            {"id": 1, "name": "grass", "properties": {
                "heat": {"default_value": 10, "min_value": 0, "max_value": 100, "integer_only": false}
            }},
            {"id": 2, "name": "rabbit", "properties": {
                "energy": {"default_value": 8, "min_value": 0, "max_value": 100, "integer_only": true}
            }}
        ],
        "neighborhood": {"offsets": [[-1, 0], [1, 0], [0, -1], [0, 1]]},
        "boundary": {"kind": "wrap"},
        "rules": []
    }))
    .unwrap()
}

fn random_value() -> Value {
    json!({
        "kind": "random",
        "cells": [
            {"type_id": 0, "weight": 30},
            {"type_id": 1, "weight": 70, "properties": {"heat": {"min": 0.25, "max": 99.5}}}
        ],
        "agents": [
            {"type_id": 2, "count": 3, "cell_type": 1, "properties": {"energy": {"min": 8, "max": 12}}}
        ]
    })
}

fn initialization(value: Value) -> Initialization {
    serde_json::from_value(value).unwrap()
}

#[test]
fn description_must_contain_text_and_is_preserved() {
    let request: InterpretationRequest = serde_json::from_value(json!({
        "description": "  Iepurii caută iarbă.  "
    }))
    .unwrap();
    assert!(request.validate().is_ok());
    assert_eq!(request.description, "  Iepurii caută iarbă.  ");

    for description in ["", " \n\t "] {
        let request = InterpretationRequest {
            description: description.to_owned(),
        };
        assert!(request.validate().is_err());
    }
    assert!(
        serde_json::from_value::<InterpretationRequest>(json!({
            "description": "A forest", "seed": 42
        }))
        .is_err()
    );
}

#[test]
fn response_variants_validate_and_round_trip_with_their_status() {
    for value in [
        json!({
            "status": "ready", "summary": "Grass and rabbits",
            "automaton": automaton(), "initialization": random_value()
        }),
        json!({"status": "needs_clarification", "questions": ["What is the reproduction threshold?"]}),
        json!({"status": "unsupported", "message": "This action is not supported"}),
    ] {
        let response: InterpretationResponse = serde_json::from_value(value.clone()).unwrap();
        response.validate().unwrap();
        let encoded = serde_json::to_value(&response).unwrap();
        assert_eq!(encoded["status"], value["status"]);
        let restored: InterpretationResponse = serde_json::from_value(encoded.clone()).unwrap();
        assert_eq!(serde_json::to_value(restored).unwrap(), encoded);
    }
}

#[test]
fn response_messages_cannot_be_empty_and_variants_cannot_be_mixed() {
    for value in [
        json!({"status": "ready", "summary": " ", "automaton": automaton(), "initialization": random_value()}),
        json!({"status": "needs_clarification", "questions": []}),
        json!({"status": "needs_clarification", "questions": ["What threshold?", " "]}),
        json!({"status": "unsupported", "message": "\t"}),
    ] {
        let response: InterpretationResponse = serde_json::from_value(value).unwrap();
        assert!(response.validate().is_err());
    }
    for value in [
        json!({"status": "unknown", "message": "Unknown status"}),
        json!({"status": "ready", "summary": "Missing definition"}),
        json!({"status": "unsupported", "message": "Unsupported", "questions": []}),
        json!({"status": "needs_clarification", "questions": ["Which type?"], "automaton": automaton()}),
    ] {
        assert!(serde_json::from_value::<InterpretationResponse>(value).is_err());
    }
}

#[test]
fn accepts_relative_weights_decimal_ranges_and_omitted_property_overrides() {
    let mut value = random_value();
    value["cells"][0]["weight"] = json!(3);
    value["cells"][1]["weight"] = json!(7);
    value["agents"][0]
        .as_object_mut()
        .unwrap()
        .remove("properties");
    value["cells"][1]
        .as_object_mut()
        .unwrap()
        .remove("properties");
    let plan = initialization(value);
    plan.validate_for_grid(&automaton(), 3, 3).unwrap();

    let Initialization::Random { cells, agents } = plan else {
        panic!("Expected random initialization");
    };
    assert!(cells[1].properties.is_empty());
    assert!(agents[0].properties.is_empty());
    initialization(random_value())
        .validate(&automaton())
        .unwrap();
}

#[test]
fn rejects_unknown_cell_agent_terrain_and_property_references() {
    for (path, replacement, expected) in [
        (
            "/cells/0/type_id",
            json!(99),
            "Cell group 0: Unknown object type id 99",
        ),
        (
            "/agents/0/type_id",
            json!(99),
            "Agent group 0: Unknown object type id 99",
        ),
        (
            "/agents/0/cell_type",
            json!(99),
            "Cell type: Unknown object type id 99",
        ),
        (
            "/cells/0/properties",
            json!({"energy": {"min": 1, "max": 2}}),
            "Unknown property 'energy' for type 0",
        ),
        (
            "/agents/0/properties",
            json!({"heat": {"min": 1, "max": 2}}),
            "Unknown property 'heat' for type 2",
        ),
    ] {
        let mut value = random_value();
        if path.ends_with("/properties") {
            let object_path = path.strip_suffix("/properties").unwrap();
            value.pointer_mut(object_path).unwrap()["properties"] = replacement;
        } else {
            *value.pointer_mut(path).unwrap() = replacement;
        }
        let error = initialization(value).validate(&automaton()).unwrap_err();
        assert!(error.contains(expected), "{error}");
    }
}

#[test]
fn weights_require_a_finite_positive_sum() {
    for weight in [-1.0, f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        let mut plan = initialization(random_value());
        let Initialization::Random { cells, .. } = &mut plan else {
            unreachable!();
        };
        cells[0].weight = weight;
        assert!(plan.validate(&automaton()).is_err());
    }
    for weights in [vec![], vec![0.0, 0.0], vec![f64::MAX, f64::MAX]] {
        let mut plan = initialization(random_value());
        let Initialization::Random { cells, .. } = &mut plan else {
            unreachable!();
        };
        cells.truncate(weights.len());
        for (cell, weight) in cells.iter_mut().zip(weights) {
            cell.weight = weight;
        }
        let error = plan.validate(&automaton()).unwrap_err();
        assert!(error.contains("positive sum"), "{error}");
    }
}

#[test]
fn property_ranges_respect_bounds_order_and_integer_requirements() {
    for (min, max) in [
        (12.0, 8.0),
        (-1.0, 8.0),
        (8.0, 101.0),
        (8.5, 12.0),
        (8.0, 12.5),
    ] {
        let mut value = random_value();
        value["agents"][0]["properties"]["energy"] = json!({"min": min, "max": max});
        let error = initialization(value).validate(&automaton()).unwrap_err();
        assert!(
            error.contains("Agent group 0: Property 'energy'"),
            "{error}"
        );
    }
    for non_finite in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        for minimum in [true, false] {
            let mut plan = initialization(random_value());
            let Initialization::Random { cells, .. } = &mut plan else {
                unreachable!();
            };
            let range = cells[1].properties.get_mut("heat").unwrap();
            if minimum {
                range.min = non_finite;
            } else {
                range.max = non_finite;
            }
            assert!(plan.validate(&automaton()).is_err());
        }
    }
}

#[test]
fn active_constrained_agents_require_terrain_that_can_be_generated() {
    let mut value = random_value();
    value["cells"][1]["weight"] = json!(0);
    let error = initialization(value.clone())
        .validate(&automaton())
        .unwrap_err();
    assert!(
        error.contains("Cell type 1 has no positive weight"),
        "{error}"
    );

    value["agents"][0]["count"] = json!(0);
    initialization(value.clone())
        .validate(&automaton())
        .unwrap();
    value["agents"][0]["count"] = json!(3);
    value["agents"][0]["cell_type"] = Value::Null;
    initialization(value).validate(&automaton()).unwrap();
}

#[test]
fn grid_capacity_checks_all_agents_and_handles_overflow_without_allocation() {
    let definition = automaton();
    let mut value = random_value();
    value["agents"][0]["count"] = json!(9);
    initialization(value.clone())
        .validate_for_grid(&definition, 3, 3)
        .unwrap();
    value["agents"][0]["count"] = json!(10);
    let error = initialization(value)
        .validate_for_grid(&definition, 3, 3)
        .unwrap_err();
    assert!(error.contains("Agent count exceeds"), "{error}");

    let plan = initialization(random_value());
    for (rows, columns) in [(0, 3), (3, 0), (usize::MAX, 2)] {
        assert!(plan.validate_for_grid(&definition, rows, columns).is_err());
    }
    let mut overflowing = plan;
    let Initialization::Random { agents, .. } = &mut overflowing else {
        unreachable!();
    };
    let mut extra = agents[0].clone();
    agents[0].count = usize::MAX;
    extra.count = 1;
    agents.push(extra);
    let error = overflowing
        .validate_for_grid(&definition, 3, 3)
        .unwrap_err();
    assert!(error.contains("Total agent count is too large"), "{error}");
}

#[test]
fn world_budget_includes_cells_agents_and_declared_properties() {
    let definition = automaton();
    let mut value = random_value();
    value["agents"][0]["count"] = json!(0);
    initialization(value.clone())
        .validate_for_grid(&definition, 200, 250)
        .unwrap();
    assert!(
        initialization(value.clone())
            .validate_for_grid(&definition, 1, 50_001)
            .is_err()
    );

    value["agents"][0]["count"] = json!(1);
    initialization(value.clone())
        .validate_for_grid(&definition, 1, 49_999)
        .unwrap();
    value["agents"][0]["count"] = json!(2);
    let error = initialization(value)
        .validate_for_grid(&definition, 1, 49_999)
        .unwrap_err();
    assert!(error.contains("100000 state/property units"), "{error}");
}

#[test]
fn every_existing_example_can_be_used_as_a_fixed_interpretation() {
    for source in [
        include_str!("../examples/game-of-life.json"),
        include_str!("../examples/forest-fire.json"),
        include_str!("../examples/diffusion.json"),
        include_str!("../examples/artificial-ecosystem.json"),
    ] {
        let request: SimulationRequest = serde_json::from_str(source).unwrap();
        let rows = request.initial_world.height();
        let columns = request.initial_world.width();
        let plan = Initialization::Fixed {
            world: request.initial_world,
        };
        plan.validate_for_grid(&request.automaton, rows, columns)
            .unwrap();
        assert!(
            plan.validate_for_grid(&request.automaton, rows + 1, columns)
                .is_err()
        );
        let response = InterpretationResponse::Ready {
            summary: request.automaton.name.clone(),
            automaton: request.automaton,
            initialization: plan,
        };
        response.validate().unwrap();
        let restored: InterpretationResponse =
            serde_json::from_str(&serde_json::to_string(&response).unwrap()).unwrap();
        restored.validate().unwrap();
    }
}

#[test]
fn fixed_initialization_rejects_invalid_worlds_and_excessive_size() {
    let request: SimulationRequest =
        serde_json::from_str(include_str!("../examples/artificial-ecosystem.json")).unwrap();
    let mut outside = request.initial_world.clone();
    outside.agents[0].position.row = outside.height();
    let mut duplicate = request.initial_world.clone();
    duplicate.agents[1].id = duplicate.agents[0].id;
    let mut unknown = request.initial_world.clone();
    unknown.cells[0][0].type_id = 99;
    let mut missing = request.initial_world.clone();
    missing.agents[0].state.properties.clear();
    let mut ragged = request.initial_world.clone();
    ragged.cells[0].pop();
    for world in [outside, duplicate, unknown, missing, ragged] {
        assert!(
            Initialization::Fixed { world }
                .validate(&request.automaton)
                .is_err()
        );
    }
    let mut oversized = request.initial_world;
    oversized.cells = vec![vec![oversized.cells[0][0].clone(); 50_001]];
    oversized.agents.clear();
    let error = Initialization::Fixed { world: oversized }
        .validate(&request.automaton)
        .unwrap_err();
    assert!(error.contains("Initial world exceeds"), "{error}");
}

#[test]
fn interpretations_enforce_existing_rule_and_expression_limits() {
    let mut rule = json!({
        "target": "cell", "condition": {"kind": "always"}, "probability": 1,
        "actions": [{"kind": "set_type", "type_id": 0}]
    });
    let mut too_many = automaton();
    too_many.rules = vec![serde_json::from_value(rule.clone()).unwrap(); 65];
    let error = initialization(random_value())
        .validate(&too_many)
        .unwrap_err();
    assert!(error.contains("At most 64 rules"), "{error}");

    for _ in 0..20 {
        rule["condition"] = json!({"kind": "not", "args": rule["condition"].clone()});
    }
    let mut too_deep = automaton();
    too_deep.rules.push(serde_json::from_value(rule).unwrap());
    let error = initialization(random_value())
        .validate(&too_deep)
        .unwrap_err();
    assert!(error.contains("Rule nesting exceeds depth 16"), "{error}");

    let mut response = json!({
        "status": "ready", "summary": "Invalid definition",
        "automaton": automaton(), "initialization": random_value()
    });
    response["automaton"]["name"] = json!(" ");
    let parsed: InterpretationResponse = serde_json::from_value(response).unwrap();
    assert!(parsed.validate().is_err());
}

#[test]
fn initialization_json_rejects_unknown_fields_and_invalid_numeric_types() {
    for (path, replacement) in [
        ("/kind", json!("unknown")),
        ("/agents/0/count", json!(-1)),
        ("/agents/0/count", json!(1.5)),
        ("/cells/0/type_id", json!(256)),
        ("/cells/0/weight", json!("high")),
        (
            "/agents/0/properties/energy",
            json!({"min": 8, "max": 12, "extra": true}),
        ),
    ] {
        let mut value = random_value();
        *value.pointer_mut(path).unwrap() = replacement;
        assert!(serde_json::from_value::<Initialization>(value).is_err());
    }
    let mut value = random_value();
    value["world"] = json!({"cells": [], "agents": []});
    assert!(serde_json::from_value::<Initialization>(value).is_err());
    let mut value = random_value();
    value["cells"][0]["weigth"] = json!(20);
    assert!(serde_json::from_value::<Initialization>(value).is_err());
}

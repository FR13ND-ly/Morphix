"""Local, controlled-language compiler. No model or conversational-agent calls."""

import ast
import copy
import json
import math
import re
import unicodedata
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "backend/examples"
NUMBER = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)"
MOORE = [[r, c] for r in (-1, 0, 1) for c in (-1, 0, 1) if r or c]
ALIASES = {
    "game of life": "game-of-life", "jocul vietii": "game-of-life", "conway": "game-of-life",
    "difuzie": "diffusion", "diffusion": "diffusion", "heat diffusion": "diffusion",
    "incendiu de padure": "forest-fire", "forest fire": "forest-fire",
    "ecosistem cu agenti": "artificial-ecosystem", "artificial ecosystem": "artificial-ecosystem",
}


class DescriptionError(ValueError):
    pass


def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                   if not unicodedata.combining(c)).strip()


def constant(value):
    if not math.isfinite(value):
        raise DescriptionError("Numerele trebuie să fie finite.")
    return {"kind": "constant", "args": value}


class Compiler:
    def __init__(self):
        self.model = {"name": "Automat descris", "object_types": [],
                      "neighborhood": {"offsets": copy.deepcopy(MOORE)},
                      "boundary": {"kind": "wrap"}, "rules": []}
        self.cells, self.agents, self.names = [], [], {}
        self.initialization = None
        self.fixed = None
        self.fixed_agents = []
        self.fixed_values = []
        self.explicit_initialization = False
        self.ranges = {}
        self.explicit_ranges = False
        self.explicit_rules = False
        self.static = False

    def type_id(self, name):
        name = name.strip()
        if name.isdecimal() and int(name) < len(self.model["object_types"]):
            return int(name)
        if name not in self.names:
            raise DescriptionError(f"Tip necunoscut: «{name}». Declară-l în lista de tipuri.")
        return self.names[name]

    def state(self, type_id):
        return {"type_id": type_id, "properties": {
            name: definition["default_value"]
            for name, definition in self.model["object_types"][type_id]["properties"].items()}}

    def declare(self, text, agents=False):
        for name in re.split(r"\s*,\s*", text):
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
                raise DescriptionError("Folosește nume de tipuri formate dintr-un cuvânt sau cu underscore.")
            if name in self.names:
                raise DescriptionError(f"Tip declarat de două ori: {name}.")
            type_id = len(self.model["object_types"])
            if type_id > 255:
                raise DescriptionError("Sunt permise cel mult 256 de tipuri.")
            self.names[name] = type_id
            self.model["object_types"].append({"id": type_id, "name": name, "properties": {}})
            (self.agents if agents else self.cells).append(type_id)

    def preset(self, name):
        source = json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))
        self.model = source["automaton"]
        self.names = {t["name"]: t["id"] for t in self.model["object_types"]}
        self.agents = sorted({a["state"]["type_id"] for a in source["initial_world"]["agents"]})
        self.cells = [t["id"] for t in self.model["object_types"] if t["id"] not in self.agents]
        translations = {"dead": ["mort", "moarta", "gol"], "alive": ["viu", "vie"],
                        "empty": ["gol"], "tree": ["copac"], "fire": ["foc"],
                        "grass": ["iarba"], "rabbit": ["iepure"], "fox": ["vulpe"]}
        for original, alternatives in translations.items():
            if original in self.names:
                self.names.update({alias: self.names[original] for alias in alternatives})
        weights = {"game-of-life": [7, 3], "forest-fire": [60, 38, 2],
                   "artificial-ecosystem": [3, 7], "diffusion": [1]}[name]
        self.initialization = {"kind": "random", "cells": [
            {"type_id": type_id, "weight": weight} for type_id, weight in zip(self.cells, weights)],
            "agents": [{"type_id": type_id, "count": sum(a["state"]["type_id"] == type_id
                         for a in source["initial_world"]["agents"])} for type_id in self.agents]}
        if name == "diffusion":
            self.ranges["temperature"] = {"min": 0, "max": 100}

    def expression(self, text):
        if len(text) > 2000:
            raise DescriptionError("Expresia este prea lungă.")
        try:
            tree = ast.parse(text.strip(), mode="eval")
        except (SyntaxError, RecursionError):
            raise DescriptionError(f"Expresie nerecunoscută: {text}") from None
        if sum(1 for _ in ast.walk(tree)) > 128:
            raise DescriptionError("Expresia este prea complexă.")
        operations = {ast.Add: "add", ast.Sub: "subtract", ast.Mult: "multiply", ast.Div: "divide", ast.Pow: "power"}
        def compile_node(node, depth=0):
            if depth > 16:
                raise DescriptionError("Expresia este prea adâncă.")
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return constant(float(node.value))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = compile_node(node.operand, depth + 1)
                return value if isinstance(node.op, ast.UAdd) else {"kind": "subtract", "args": [constant(0), value]}
            if isinstance(node, ast.Name):
                if not any(node.id in t["properties"] for t in self.model["object_types"]):
                    raise DescriptionError(f"Proprietate necunoscută: {node.id}.")
                return {"kind": "property", "args": node.id}
            if isinstance(node, ast.BinOp) and type(node.op) in operations:
                return {"kind": operations[type(node.op)], "args": [compile_node(node.left, depth + 1), compile_node(node.right, depth + 1)]}
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
                names = [arg.id if isinstance(arg, ast.Name) else arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None for arg in node.args]
                if not all(isinstance(name, str) for name in names):
                    raise DescriptionError("Funcțiile de vecinătate primesc nume de tipuri sau proprietăți.")
                function = node.func.id
                if function in ("vecini", "neighbors", "agenti_vecini", "neighbor_agents") and len(names) == 1:
                    kind = "count_neighbor_agents" if function in ("agenti_vecini", "neighbor_agents") else "count_neighbors"
                    return {"kind": kind, "args": {"type_id": self.type_id(names[0])}}
                if function in ("suma_vecini", "sum_neighbors") and len(names) == 1:
                    self.expression(names[0])
                    return {"kind": "sum_neighbors", "args": {"property": names[0]}}
            raise DescriptionError("Expresiile acceptă numere, proprietăți, aritmetică și funcțiile de vecinătate documentate.")
        return compile_node(tree.body)

    @staticmethod
    def split_boolean(text, words):
        depth = 0
        for index, character in enumerate(text):
            if character == "(": depth += 1
            elif character == ")": depth -= 1
            if depth == 0:
                for word in words:
                    marker = f" {word} "
                    if text.startswith(marker, index):
                        return text[:index], text[index + len(marker):]
        return None

    def condition(self, text, depth=0):
        text = text.strip()
        if depth > 16:
            raise DescriptionError("Condiția este prea adâncă.")
        if text.startswith("(") and text.endswith(")"):
            level = 0
            encloses = True
            for index, character in enumerate(text):
                level += (character == "(") - (character == ")")
                if level == 0 and index < len(text) - 1: encloses = False
            if encloses: return self.condition(text[1:-1], depth + 1)
        for words, kind in ((("sau", "or"), "any"), (("si", "and"), "all")):
            parts = self.split_boolean(text, words)
            if parts:
                return {"kind": kind, "args": [self.condition(part, depth + 1) for part in parts]}
        if text in ("mereu", "intotdeauna", "always"):
            return {"kind": "always"}
        if text.startswith(("nu ", "not ")):
            return {"kind": "not", "args": self.condition(text.split(" ", 1)[1], depth + 1)}
        match = re.fullmatch(r"(?:vecinul|neighbor)\s*\((-?\d+)\s*,\s*(-?\d+)\) (?:este|is) ([a-z0-9_]+)", text)
        if match:
            offset = [int(match[1]), int(match[2])]
            if offset not in self.model["neighborhood"]["offsets"]:
                raise DescriptionError("Offsetul vecinului trebuie inclus în vecinătatea declarată.")
            return {"kind": "neighbor_type_is", "args": {"offset": offset, "type_id": self.type_id(match[3])}}
        match = re.fullmatch(r"(?:celula este|cell is|agentul este|agent is|este|is) ([a-z0-9_]+)", text)
        if match:
            return {"kind": "type_is", "args": self.type_id(match[1])}
        match = re.fullmatch(r"(?:celula de sub agent este|terrain is) ([a-z0-9_]+)", text)
        if match:
            return {"kind": "cell_type_is", "args": self.type_id(match[1])}
        match = re.fullmatch(r"(?:are|has) (exact|exactly|cel putin|at least|cel mult|at most|mai putin de|less than|mai mult de|more than) (\d+) (?:vecini|neighbors|agenti vecini|neighbor agents)(?: de tip| of type)? ([a-z0-9_]+)", text)
        if match:
            operators = {"exact": "equal", "exactly": "equal", "cel putin": "greater_or_equal", "at least": "greater_or_equal",
                         "cel mult": "less_or_equal", "at most": "less_or_equal", "mai putin de": "less", "less than": "less",
                         "mai mult de": "greater", "more than": "greater"}
            return {"kind": "compare", "args": {"left": {"kind": "count_neighbor_agents" if "agenti vecini" in text or "neighbor agents" in text else "count_neighbors", "args": {"type_id": self.type_id(match[3])}},
                    "operator": {"kind": operators[match[1]]}, "right": constant(int(match[2]))}}
        match = re.fullmatch(r"(.+?)\s*(>=|<=|==|!=|>|<|=)\s*(.+)", text)
        if match:
            operator = {">=": "greater_or_equal", "<=": "less_or_equal", "==": "equal", "=": "equal", "!=": "not_equal", ">": "greater", "<": "less"}[match[2]]
            return {"kind": "compare", "args": {"left": self.expression(match[1]), "operator": {"kind": operator}, "right": self.expression(match[3])}}
        raise DescriptionError(f"Condiție nerecunoscută: «{text}».")

    def actions(self, text, target):
        actions = []
        for part in re.split(r"\s+(?:si|and)\s+", text.strip()):
            match = re.fullmatch(r"(?:devine|becomes) ([a-z0-9_]+)", part)
            if match:
                type_id = self.type_id(match[1])
                if type_id not in (self.cells if target == "cell" else self.agents):
                    raise DescriptionError("Schimbarea tipului trebuie să rămână în categoria celule/agenți a regulii.")
                actions.append({"kind": "set_type", "type_id": type_id}); continue
            match = re.fullmatch(r"(?:seteaza|set) ([a-z][a-z0-9_]*) (?:la|to) (.+)", part)
            if not match: match = re.fullmatch(r"([a-z][a-z0-9_]*)\s*=\s*(.+)", part)
            if match:
                self.expression(match[1])
                actions.append({"kind": "set_property", "property": match[1], "value": self.expression(match[2])}); continue
            match = re.fullmatch(r"(creste|scade|increase|decrease) ([a-z][a-z0-9_]*) (?:cu|by) (.+)", part)
            if match:
                value = {"kind": "add" if match[1] in ("creste", "increase") else "subtract", "args": [self.expression(match[2]), self.expression(match[3])]}
                actions.append({"kind": "set_property", "property": match[2], "value": value}); continue
            if target == "agent":
                match = re.fullmatch(r"(?:terenul devine|celula devine|terrain becomes) ([a-z0-9_]+)", part)
                if match:
                    type_id = self.type_id(match[1])
                    if type_id not in self.cells: raise DescriptionError("Terenul trebuie să fie un tip de celulă.")
                    actions.append({"kind": "set_cell_type", "type_id": type_id}); continue
                match = re.fullmatch(r"(?:seteaza proprietatea celulei|set terrain property) ([a-z][a-z0-9_]*) (?:la|to) (.+)", part)
                if match:
                    self.expression(match[1])
                    actions.append({"kind": "set_cell_property", "property": match[1], "value": self.expression(match[2])}); continue
                if part in ("dispare", "dies", "is removed"):
                    actions.append({"kind": "remove_agent"}); continue
                match = re.fullmatch(r"(?:se deplaseaza|moves) (aleatoriu|randomly|spre primul|to the first) (?:intr-un vecin liber|vecin liber|(?:to a )?free neighbor)(?: (?:de tip|of type) ([a-z0-9_]+))?", part)
                if match:
                    terrain = None if match[2] is None else self.type_id(match[2])
                    if terrain is not None and terrain not in self.cells: raise DescriptionError("Terenul trebuie să fie un tip de celulă.")
                    actions.append({"kind": "move_to_free_neighbor", "selection": "random" if match[1] in ("aleatoriu", "randomly") else "first", "cell_type": terrain}); continue
                match = re.fullmatch(r"(?:se deplaseaza|moves) (aleatoriu|randomly|spre prima|to the first) (?:intr-o celula libera|celula libera|(?:to a )?free cell)(?: (?:de tip|of type) ([a-z0-9_]+))?", part)
                if match:
                    terrain = self.type_id(match[2]) if match[2] else None
                    if terrain is not None and terrain not in self.cells: raise DescriptionError("Terenul trebuie să fie un tip de celulă.")
                    actions.append({"kind": "move_to_free_cell", "selection": "random" if match[1] in ("aleatoriu", "randomly") else "first", "cell_type": terrain}); continue
                match = re.fullmatch(r"(?:se deplaseaza cu|moves by) \((.+),\s*(.+)\)", part)
                if match:
                    actions.append({"kind": "move", "row_offset": self.expression(match[1]), "col_offset": self.expression(match[2])}); continue
                match = re.fullmatch(r"(?:consuma un vecin|consumes a neighbor) ([a-z0-9_]+)", part)
                if match:
                    prey = self.type_id(match[1])
                    if prey not in self.agents: raise DescriptionError("Prada trebuie să fie un tip de agent.")
                    actions.extend([{"kind": "remove_neighbor_agent", "type_id": prey, "selection": "first"}, {"kind": "move_to_removed_neighbor"}]); continue
                match = re.fullmatch(r"(?:creeaza agent|spawn agent) ([a-z0-9_]+) (?:la|at) \((.+),\s*(.+)\)", part)
                if match:
                    child = self.type_id(match[1])
                    if child not in self.agents: raise DescriptionError("Se pot crea doar tipuri declarate ca agenți.")
                    actions.append({"kind": "spawn_agent", "type_id": child, "row_offset": self.expression(match[2]), "col_offset": self.expression(match[3])}); continue
            match = re.fullmatch(r"(?:trimite|send) (.+) ([a-z][a-z0-9_]*) (?:fiecarui vecin|to each neighbor)", part)
            if match and target == "cell":
                self.expression(match[2])
                actions.extend({"kind": "add_neighbor_property", "offset": offset, "property": match[2], "value": self.expression(match[1])} for offset in self.model["neighborhood"]["offsets"]); continue
            raise DescriptionError(f"Acțiune nerecunoscută: «{part}».")
        if not actions or len(actions) > 64:
            raise DescriptionError("Regula trebuie să conțină între 1 și 64 de acțiuni.")
        kinds = [action["kind"] for action in actions]
        if "remove_agent" in kinds and len(actions) != 1:
            raise DescriptionError("Dispariția agentului trebuie să fie singura acțiune a regulii.")
        if sum(kind in ("move", "move_to_free_neighbor", "move_to_free_cell", "move_to_removed_neighbor") for kind in kinds) > 1:
            raise DescriptionError("O regulă poate conține o singură deplasare.")
        if kinds.count("spawn_agent") > 1 or kinds.count("remove_neighbor_agent") > 1:
            raise DescriptionError("O regulă poate crea și consuma cel mult câte un agent.")
        return actions

    def rule(self, text, agent=False):
        if not self.explicit_rules:
            self.model["rules"] = []; self.explicit_rules = True
        target = "agent" if agent else "cell"
        prefix = re.match(r"(?:daca|if)\s+", text)
        parts = None
        if prefix:
            body = text[prefix.end():]
            level = 0
            for index, character in enumerate(body):
                level += (character == "(") - (character == ")")
                if level == 0:
                    marker = next((token for token in (",", " atunci ", " then ") if body.startswith(token, index)), None)
                    if marker:
                        parts = (body[:index].strip(), body[index + len(marker):].strip()); break
        if not parts or not all(parts):
            raise DescriptionError("Scrie regula astfel: dacă <condiție>, <acțiune>.")
        condition, action_text = parts; probability = 1.0
        chance = re.search(r"\s+(?:cu probabilitate|with probability)\s+(.+)$", action_text)
        if chance:
            value = chance[1].strip()
            if value.endswith("%"):
                probability = float(value[:-1]) / 100
            else:
                expression = self.expression(value)
                probability = expression["args"] if expression["kind"] == "constant" else expression
            if isinstance(probability, (int, float)) and not 0 <= probability <= 1:
                raise DescriptionError("Probabilitatea trebuie să fie între 0 și 1 sau între 0% și 100%.")
            action_text = action_text[:chance.start()]
        self.model["rules"].append({"target": target, "condition": self.condition(condition),
                                    "probability": probability, "actions": self.actions(action_text, target)})

    def compile(self, description):
        clauses = [part.strip().rstrip(".") for part in re.split(r";|\n|\.(?=\s+[a-z])", normalize(description)) if part.strip()]
        if len(clauses) > 128:
            raise DescriptionError("Descrierea are prea multe propoziții.")
        remaining = []
        for clause in clauses:
            title = re.sub(r"^(?:simuleaza|simulate|vreau o simulare de|creeaza)\s+", "", clause)
            if title in ALIASES:
                if self.model["object_types"]: raise DescriptionError("Declară un singur automat într-o descriere.")
                self.preset(ALIASES[title]); continue
            match = re.fullmatch(r"(?:tipuri(?: de celule)?|cell types|celulele pot fi)\s*:\s*(.+)", clause)
            agent = re.fullmatch(r"(?:tipuri de agenti|agent types)\s*:\s*(.+)", clause)
            if match or agent:
                self.declare((match or agent)[1], agents=bool(agent)); continue
            remaining.append(clause)
        if not self.cells:
            raise DescriptionError("Ce tipuri de celule există? De exemplu: «Tipuri: gol, viu». Poți folosi și numele unui exemplu cunoscut.")
        later = []
        for clause in remaining:
            match = re.fullmatch(r"(?:nume|name)\s*:\s*(.+)", clause)
            if match: self.model["name"] = match[1]; continue
            match = re.fullmatch(r"(?:proprietate|property) ([a-z][a-z0-9_]*) (?:pentru|for) ([a-z0-9_]+)\s*:\s*(.+)", clause)
            if match:
                if len(match[1]) > 64: raise DescriptionError("Numele proprietății poate avea cel mult 64 de caractere.")
                fields = dict(re.findall(rf"(implicit|default|minim|min|maxim|max)\s+({NUMBER})", match[3]))
                minimum = float(fields.get("minim", fields.get("min", "0")))
                maximum = float(fields.get("maxim", fields.get("max", "100")))
                default = float(fields.get("implicit", fields.get("default", str(minimum))))
                integer = bool(re.search(r"\b(intreg|integer)\b", match[3]))
                residue = re.sub(rf"(?:implicit|default|minim|min|maxim|max)\s+{NUMBER}|\b(?:intreg|integer|real)\b|[ ,]", "", match[3])
                if residue or not all(math.isfinite(v) for v in (minimum, maximum, default)) or not minimum <= default <= maximum:
                    raise DescriptionError("Proprietatea trebuie să aibă limite finite și valoarea implicită în interval.")
                if integer and any(v != int(v) for v in (minimum, maximum, default)):
                    raise DescriptionError("Limitele și valoarea implicită ale unei proprietăți întregi trebuie să fie întregi.")
                self.model["object_types"][self.type_id(match[2])]["properties"][match[1]] = {
                    "default_value": default, "min_value": minimum, "max_value": maximum, "integer_only": integer}
                continue
            later.append(clause)
        rules = []
        for clause in later:
            match = re.fullmatch(r"(?:vecinatate|neighborhood)\s*:\s*(.+)", clause)
            if match:
                value = match[1]
                if value in ("moore", "8", "8 vecini", "8 neighbors"): offsets = copy.deepcopy(MOORE)
                elif value in ("von neumann", "4", "4 vecini", "4 neighbors"): offsets = [[-1, 0], [1, 0], [0, -1], [0, 1]]
                else:
                    found = re.findall(r"\((-?\d+)\s*,\s*(-?\d+)\)", value)
                    if not found or re.sub(r"\(-?\d+\s*,\s*-?\d+\)|[ ,]", "", value): raise DescriptionError("Vecinătate: Moore, von Neumann sau o listă de offseturi (r,c).")
                    offsets = [[int(a), int(b)] for a, b in found]
                if not 1 <= len(offsets) <= 32 or [0, 0] in offsets or len({tuple(o) for o in offsets}) != len(offsets) or any(abs(v) > 2**31 - 1 for o in offsets for v in o):
                    raise DescriptionError("Offseturile trebuie să fie distincte, nenule și valide; maximum 32.")
                self.model["neighborhood"] = {"offsets": offsets}; continue
            match = re.fullmatch(r"(?:margini|boundary)\s*:\s*(.+)", clause)
            if match:
                if match[1] in ("circulare", "periodice", "wrap", "periodic"):
                    self.model["boundary"] = {"kind": "wrap"}
                else:
                    fixed = re.fullmatch(r"(?:fixe|fixed) ([a-z0-9_]+)", match[1])
                    if not fixed: raise DescriptionError("Margini: circulare sau fixe urmate de tipul celulei exterioare.")
                    type_id = self.type_id(fixed[1])
                    if type_id not in self.cells: raise DescriptionError("Marginea trebuie să fie un tip de celulă.")
                    self.model["boundary"] = {"kind": "fixed", "state": self.state(type_id)}
                continue
            match = re.fullmatch(r"(?:initializare|initialization)\s*:\s*(.+)", clause)
            if match:
                self.explicit_initialization = True
                cells = []
                for group in match[1].split(","):
                    pair = re.fullmatch(rf"\s*([a-z0-9_]+)\s+({NUMBER})%?\s*", group)
                    if not pair: raise DescriptionError("Inițializare: nume pondere, nume pondere; de exemplu «gol 70%, viu 30%».")
                    type_id, weight = self.type_id(pair[1]), float(pair[2])
                    if type_id not in self.cells or not math.isfinite(weight) or weight < 0: raise DescriptionError("Ponderile celulelor trebuie să fie finite și nenegative.")
                    cells.append({"type_id": type_id, "weight": weight})
                if not math.isfinite(sum(c["weight"] for c in cells)) or sum(c["weight"] for c in cells) <= 0: raise DescriptionError("Suma ponderilor trebuie să fie pozitivă și finită.")
                agents = self.initialization["agents"] if self.initialization else []
                self.initialization = {"kind": "random", "cells": cells, "agents": agents}; continue
            match = re.fullmatch(r"(?:valori initiale|initial values)\s*:\s*([a-z][a-z0-9_]*) (?:intre|between)\s+(.+?)\s+(?:si|and)\s+(.+)", clause)
            if match:
                minimum, maximum = float(match[2]), float(match[3])
                if not math.isfinite(minimum) or not math.isfinite(maximum) or minimum > maximum: raise DescriptionError("Interval inițial invalid.")
                self.expression(match[1]); self.ranges[match[1]] = {"min": minimum, "max": maximum}; self.explicit_ranges = True; continue
            match = re.fullmatch(rf"(?:valoare initiala|initial value) ([a-z][a-z0-9_]*) (?:la|at)\s*\((\d+)\s*,\s*(\d+)\)\s*:\s*({NUMBER})", clause)
            if match:
                self.fixed_values.append((match[1], int(match[2]), int(match[3]), float(match[4]))); continue
            match = re.fullmatch(r"(?:agenti|agents)\s*:\s*(.+)", clause)
            if match:
                groups = []
                for group in match[1].split(","):
                    pair = re.fullmatch(r"\s*([a-z0-9_]+)\s+(\d+)(?:\s+(?:pe|on)\s+([a-z0-9_]+))?\s*", group)
                    if not pair: raise DescriptionError("Agenți: tip număr, opțional «pe tip_teren».")
                    type_id, count = self.type_id(pair[1]), int(pair[2])
                    if type_id not in self.agents or count > 100000: raise DescriptionError("Folosește un tip de agent și un număr de cel mult 100000.")
                    terrain = self.type_id(pair[3]) if pair[3] else None
                    if terrain is not None and terrain not in self.cells: raise DescriptionError("Terenul trebuie să fie un tip de celulă.")
                    groups.append({"type_id": type_id, "count": count, "cell_type": terrain})
                if self.initialization is None: self.initialization = {"kind": "random", "cells": [{"type_id": i, "weight": 1} for i in self.cells], "agents": []}
                self.initialization["agents"] = groups; continue
            match = re.fullmatch(r"(?:stare initiala|initial state|matrice|matrix)\s*:\s*(.+)", clause)
            if match:
                self.fixed = [[self.state(self.type_id(name)) for name in re.split(r"[ ,]+", row.strip())] for row in match[1].split("/")]
                if not self.fixed or not self.fixed[0] or len({len(row) for row in self.fixed}) != 1 or sum(map(len, self.fixed)) > 4096:
                    raise DescriptionError("Matricea trebuie să fie dreptunghiulară, nevidă, cu maximum 4096 de celule.")
                if any(state["type_id"] not in self.cells for row in self.fixed for state in row): raise DescriptionError("Matricea conține doar tipuri de celule.")
                continue
            match = re.fullmatch(r"(?:agent initial|initial agent)\s*:\s*([a-z0-9_]+) (?:la|at)\s*\((\d+)\s*,\s*(\d+)\)", clause)
            if match:
                type_id = self.type_id(match[1])
                if type_id not in self.agents: raise DescriptionError("Tipul trebuie declarat ca agent.")
                self.fixed_agents.append({"id": len(self.fixed_agents) + 1, "position": {"row": int(match[2]), "col": int(match[3])}, "state": self.state(type_id)}); continue
            match = re.fullmatch(r"(?:regula agent|agent rule|regula|rule)\s*:\s*(.+)", clause)
            if match:
                rules.append((match[1], clause.startswith(("regula agent", "agent rule")))); continue
            if clause in ("reguli: nicio schimbare", "rules: no changes"):
                self.model["rules"] = []; self.static = True; continue
            raise DescriptionError(f"Nu am interpretat propoziția «{clause[:160]}». Folosește câmpurile și regulile din ghidul formularului.")
        if self.static and rules:
            raise DescriptionError("Alege reguli de evoluție sau «nicio schimbare», fără a le combina.")
        for text, agent in rules: self.rule(text, agent)
        if not self.model["rules"] and not self.static:
            raise DescriptionError("Descrie cel puțin o regulă sau scrie «Reguli: nicio schimbare».")
        if len(self.model["rules"]) > 64: raise DescriptionError("Sunt permise cel mult 64 de reguli.")
        initialization = self.initialization or {"kind": "random", "cells": [{"type_id": i, "weight": 1} for i in self.cells], "agents": []}
        for group in initialization["cells"] + initialization["agents"]:
            definitions = self.model["object_types"][group["type_id"]]["properties"]
            group["properties"] = {name: interval for name, interval in self.ranges.items() if name in definitions}
            for name, interval in group["properties"].items():
                prop = definitions[name]
                if not prop["min_value"] <= interval["min"] <= interval["max"] <= prop["max_value"] or (prop["integer_only"] and (interval["min"] != int(interval["min"]) or interval["max"] != int(interval["max"]))):
                    raise DescriptionError(f"Intervalul inițial pentru {name} depășește limitele proprietății.")
        for group in initialization["agents"]:
            if group.get("cell_type") is not None and group["count"] > 0 and not any(
                    c["type_id"] == group["cell_type"] and c["weight"] > 0 for c in initialization["cells"]):
                raise DescriptionError("Terenul cerut pentru agenți trebuie să aibă o pondere pozitivă.")
        if self.fixed is not None:
            if self.explicit_initialization or self.explicit_ranges:
                raise DescriptionError("Pentru o matrice fixă folosește valori explicite, fără distribuții sau intervale aleatorii.")
            for name, row, col, value in self.fixed_values:
                if row >= len(self.fixed) or col >= len(self.fixed[0]): raise DescriptionError("Poziția valorii inițiale este în afara matricei.")
                state = self.fixed[row][col]
                prop = self.model["object_types"][state["type_id"]]["properties"].get(name)
                if not prop or not math.isfinite(value) or not prop["min_value"] <= value <= prop["max_value"] or (prop["integer_only"] and value != int(value)):
                    raise DescriptionError("Valoarea inițială nu respectă proprietatea celulei.")
                state["properties"][name] = value
            if any(group["count"] > 0 for group in initialization["agents"]) and not self.fixed_agents: raise DescriptionError("Pentru o matrice fixă, precizează pozițiile prin «Agent inițial: tip la (r,c)».")
            occupied = set()
            for agent in self.fixed_agents:
                r, c = agent["position"].values()
                if r >= len(self.fixed) or c >= len(self.fixed[0]) or (r, c) in occupied: raise DescriptionError("Pozițiile agenților trebuie să fie distincte și în interiorul matricei.")
                occupied.add((r, c))
            initialization = {"kind": "fixed", "world": {"cells": self.fixed, "agents": self.fixed_agents}}
        elif self.fixed_agents or self.fixed_values:
            raise DescriptionError("Pentru poziții sau valori explicite, descrie și matricea inițială.")
        if self.model["boundary"]["kind"] == "fixed":
            self.model["boundary"]["state"] = self.state(self.model["boundary"]["state"]["type_id"])
        return {"status": "ready", "summary": f"{self.model['name']}: {len(self.cells)} tipuri de celule, {len(self.agents)} tipuri de agenți, {len(self.model['rules'])} reguli. Actualizare sincronă; prima regulă potrivită se aplică. Vecinătate cu {len(self.model['neighborhood']['offsets'])} poziții; margini {self.model['boundary']['kind']}. Inițializare {initialization['kind']}. Verifică regulile afișate înainte de pornire.",
                "automaton": self.model, "initialization": initialization}


def interpret(description):
    if len(description) > 20000:
        return {"status": "unsupported", "message": "Descrierea poate avea cel mult 20000 de caractere."}
    try:
        result = Compiler().compile(description)
        nodes = 0
        def check(value, depth=0):
            nonlocal nodes
            if isinstance(value, dict):
                is_node = "kind" in value
                if is_node:
                    nodes += 1
                    if nodes > 512 or depth > 16: raise DescriptionError("Regulile sunt prea complexe: maximum 512 noduri și adâncime 16.")
                for child in value.values(): check(child, depth + int(is_node))
            elif isinstance(value, list):
                for child in value: check(child, depth)
        for rule in result["automaton"]["rules"]:
            check(rule["condition"])
            check(rule["probability"] if isinstance(rule["probability"], dict) else constant(rule["probability"]))
            check(rule["actions"])
        if result["initialization"]["kind"] == "fixed":
            world = result["initialization"]["world"]
            properties = max(len(t["properties"]) for t in result["automaton"]["object_types"])
            if (sum(map(len, world["cells"])) + len(world["agents"])) * (1 + properties) > 100000:
                raise DescriptionError("Lumea inițială depășește bugetul de 100000 de unități de stare/proprietăți.")
        if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 256 * 1024:
            raise DescriptionError("Configurația generată depășește 256 KiB. Redu matricea, proprietățile sau regulile.")
        return result
    except (DescriptionError, ValueError, OverflowError, RecursionError) as error:
        return {"status": "needs_clarification", "questions": [str(error) or "Reformulează descrierea folosind ghidul."]}

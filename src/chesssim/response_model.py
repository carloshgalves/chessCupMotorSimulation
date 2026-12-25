"""Measured local response models with independent games and configurations.

The error margins describe held-out phase means in this dataset. They are
empirical errors, never confidence bounds or product qualification decisions.
"""
from collections import defaultdict
from hashlib import sha256
from itertools import product
import json
from math import isfinite, log, sqrt
from statistics import mean

PHASES = ("opening", "middlegame", "endgame")
SCHEMA = "measured-response-model-v1"
EPS = 1e-10


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _key(vector):
    return json.dumps([float(x) for x in vector], separators=(",", ":"))


def _solve(matrix, rhs):
    """Solve a small full-rank system with partial pivoting."""
    n = len(rhs)
    a = [list(map(float, row)) + [float(value)] for row, value in zip(matrix, rhs)]
    scale = max((abs(x) for row in matrix for x in row), default=1)
    for col in range(n):
        pivot = max(range(col, n), key=lambda i: abs(a[i][col]))
        if abs(a[pivot][col]) <= EPS * max(1, scale):
            raise ValueError("Unidentified response coefficients")
        a[col], a[pivot] = a[pivot], a[col]
        divisor = a[col][col]
        a[col] = [x / divisor for x in a[col]]
        for row in range(n):
            if row != col:
                multiplier = a[row][col]
                a[row] = [x - multiplier * y for x, y in zip(a[row], a[col])]
    return [row[-1] for row in a]


def _terms(dimensions, order):
    result = [()] + [(i,) for i in range(dimensions)]
    if order == 2:
        result += [(i, j) for i in range(dimensions) for j in range(i, dimensions)]
    return result


def _features(vector, terms, centers, scales):
    normalized = [(x - center) / scale for x, center, scale in zip(vector, centers, scales)]
    result = []
    for term in terms:
        value = 1.0
        for axis in term:
            value *= normalized[axis]
        result.append(value)
    return result


def _least_squares(points, values, terms, centers, scales):
    features = [_features(point, terms, centers, scales) for point in points]
    columns = len(terms)
    gram = [[sum(row[i] * row[j] for row in features)
             for j in range(columns)] for i in range(columns)]
    rhs = [sum(row[i] * value for row, value in zip(features, values))
           for i in range(columns)]
    return _solve(gram, rhs)


def _dot(left, right):
    return sum(x * y for x, y in zip(left, right))


def _phase_means(rows):
    by_game = defaultdict(list)
    for row in rows:
        by_game[row["configuration"], row["phase"], row["game"]].append(row["delta_cp"])
    by_configuration = defaultdict(list)
    for (configuration, phase, _game), values in by_game.items():
        by_configuration[configuration, phase].append(mean(values))
    return {key: mean(values) for key, values in by_configuration.items()}


def _fit_coefficients(rows, coordinates, terms, centers, scales):
    cells = _phase_means(rows)
    coefficients = {}
    for phase in PHASES:
        keys = sorted(key for key in coordinates if (key, phase) in cells)
        if len(keys) < len(terms) + 1:
            raise ValueError("Insufficient independent response configurations")
        coefficients[phase] = _least_squares(
            [coordinates[key] for key in keys], [cells[key, phase] for key in keys],
            terms, centers, scales)
    return coefficients


def _groups(keys, folds, scope):
    ordered = sorted(keys, key=lambda key: sha256((scope + ":" + key).encode()).hexdigest())
    return {key: i % folds for i, key in enumerate(ordered)}


def _validation(rows, coordinates, terms, centers, scales, folds):
    games = sorted({row["game"] for row in rows})
    game_fold = _groups(games, folds, "response-game")
    recipe_fold = _groups(coordinates, folds, "response-configuration")
    evidence, errors, baseline_errors = [], defaultdict(list), []
    for recipe_part in range(folds):
        for game_part in range(folds):
            train = [row for row in rows if recipe_fold[row["configuration"]] != recipe_part
                     and game_fold[row["game"]] != game_part]
            held = [row for row in rows if recipe_fold[row["configuration"]] == recipe_part
                    and game_fold[row["game"]] == game_part]
            if any(not any(row["phase"] == phase for row in held) for phase in PHASES):
                raise ValueError("Missing held-out phase")
            coefs = _fit_coefficients(train, coordinates, terms, centers, scales)
            observed = _phase_means(held)
            train_means = _phase_means(train)
            baseline = {phase: mean(v for (_key, p), v in train_means.items() if p == phase)
                        for phase in PHASES}
            fold_errors = defaultdict(list)
            for (key, phase), actual in sorted(observed.items()):
                predicted = _dot(_features(coordinates[key], terms, centers, scales), coefs[phase])
                error = predicted - actual
                errors[phase].append(error)
                fold_errors[phase].append(error)
                baseline_errors.append(baseline[phase] - actual)
            evidence.append({
                "configuration_fold": recipe_part, "game_fold": game_part,
                "train_games": sorted({row["game"] for row in train}),
                "test_games": sorted({row["game"] for row in held}),
                "train_configurations": sorted({row["configuration"] for row in train}),
                "test_configurations": sorted({row["configuration"] for row in held}),
                "phase_mean_errors_cp": {phase: list(values) for phase, values in fold_errors.items()},
            })
    all_errors = [value for values in errors.values() for value in values]
    return {
        "scope": "empirical held-game and held-configuration errors",
        "unit": "phase mean per held configuration with equal weight per game",
        "folds": evidence,
        "rmse_cp": sqrt(mean(error * error for error in all_errors)),
        "constant_baseline_rmse_cp": sqrt(mean(error * error for error in baseline_errors)),
        "empirical_error_cp": {phase: max(map(abs, values)) for phase, values in errors.items()},
        "confidence_level": None,
    }


def fit_response(samples, parameter_names, *, folds=3, min_games=12, min_recipes=None):
    """Fit phase means using FIT only and validate both sources of dependence.

    Configurations sharing parameter coordinates form one group even when their
    recipe aliases differ. Multiple positions from one game receive one vote.
    A held-out fold excludes its games AND configurations from training.
    """
    names = list(parameter_names)
    if not names or len(names) != len(set(names)) or not all(isinstance(k, str) for k in names):
        raise ValueError("Unique named response parameters required")
    if type(folds) is not int or folds < 2 or type(min_games) is not int or min_games < 2:
        raise ValueError("Invalid validation support")
    rows, coordinates, seen, references = [], {}, {}, {}
    for sample in samples:
        if sample.get("arm") != "fit":
            raise ValueError("Only FIT observations may train a response model")
        if sample.get("model_eligible") is False:
            raise ValueError("Observation lacks verified model eligibility")
        values = sample.get("parameters", {})
        if set(values) != set(names) or not all(_finite(values[name]) for name in names):
            raise ValueError("Exact finite parameter coordinates required")
        if sample.get("phase") not in PHASES or not _finite(sample.get("delta_cp")):
            raise ValueError("Finite measured phase response required")
        if not isinstance(sample.get("game"), str) or not sample["game"]:
            raise ValueError("Independent game identity required")
        position = sample.get("position_id", sample["game"] + ":" + sample["phase"])
        if sample.get("reference_id") is not None:
            reference_key = (sample["game"], sample["phase"], position)
            reference = sample["reference_id"]
            if reference_key in references and references[reference_key] != reference:
                raise ValueError("Incomparable reference evaluations for one position")
            references[reference_key] = reference
        vector = [float(values[name]) for name in names]
        key = _key(vector)
        coordinates[key] = vector
        identity = (key, sample["game"], sample["phase"], position)
        if identity in seen:
            if abs(seen[identity] - sample["delta_cp"]) > EPS:
                raise ValueError("Conflicting measured response at identical coordinates and position")
            continue
        seen[identity] = sample["delta_cp"]
        rows.append({**sample, "configuration": key})
    games = sorted({row["game"] for row in rows})
    support = {phase: len({row["game"] for row in rows if row["phase"] == phase}) for phase in PHASES}
    base = {"schema": SCHEMA, "status": "NEED_MEASUREMENTS", "qualification": False,
            "parameter_names": names, "configurations": len(coordinates), "games": len(games),
            "phase_game_support": support, "reasons": [], "training_arm": "fit"}
    required = min_recipes if min_recipes is not None else len(names) + folds + 1
    if type(required) is not int or required < len(names) + 2:
        raise ValueError("Insufficient minimum configuration requirement")
    if len(coordinates) < required:
        base["reasons"].append("INSUFFICIENT_CONFIGURATIONS")
    if any(count < min_games for count in support.values()):
        base["reasons"].append("INSUFFICIENT_PHASE_SUPPORT")
    if base["reasons"]:
        return base
    vectors = list(coordinates.values())
    bounds = [[min(v[i] for v in vectors), max(v[i] for v in vectors)] for i in range(len(names))]
    if any(high - low <= EPS for low, high in bounds):
        base["reasons"].append("UNIDENTIFIED_PARAMETER")
        return base
    centers = [(low + high) / 2 for low, high in bounds]
    scales = [(high - low) / 2 for low, high in bounds]
    alternatives, failures = [], []
    for order in (1, 2):
        terms = _terms(len(names), order)
        try:
            validation = _validation(rows, coordinates, terms, centers, scales, folds)
            coefficients = _fit_coefficients(rows, coordinates, terms, centers, scales)
            alternatives.append((order, terms, coefficients, validation))
        except ValueError as exc:
            failures.append({"order": order, "reason": str(exc)})
    if not alternatives:
        base["reasons"].append("UNDERIDENTIFIED_VALIDATION")
        base["model_failures"] = failures
        return base
    best = alternatives[0]
    for option in alternatives[1:]:
        if option[3]["rmse_cp"] < best[3]["rmse_cp"] - 1e-8:
            best = option
    order, terms, coefficients, validation = best
    if (validation["rmse_cp"] > 1e-8 and validation["rmse_cp"] >=
            validation["constant_baseline_rmse_cp"] - EPS):
        base["reasons"].append("NO_VALIDATED_PREDICTIVE_GAIN")
        base["validation"] = validation
        return base
    return {**base, "status": "VALIDATED", "order": order, "terms": [list(t) for t in terms],
            "coefficients": coefficients, "centers": centers, "scales": scales,
            "measured_coordinates": sorted(vectors), "bounds": dict(zip(names, bounds)),
            "validation": validation,
            "order_selection": [{"order": item[0], "rmse_cp": item[3]["rmse_cp"]}
                                for item in alternatives],
            "order_selection_scope": "same FIT cross-validation folds; no independent confirmation",
            "model_failures": failures}


def _inside_hull(point, vectors):
    if any(all(abs(x - y) <= EPS for x, y in zip(point, vector)) for vector in vectors):
        return True
    dimensions = len(point)
    for axis, value in enumerate(point):
        if value < min(v[axis] for v in vectors) - EPS or value > max(v[axis] for v in vectors) + EPS:
            return False
    # Phase I of the simplex finds nonnegative barycentric weights. Bland's
    # pivot rule avoids enumerating n choose (d+1) simplices for every query.
    centers = [(min(v[i] for v in vectors) + max(v[i] for v in vectors)) / 2
               for i in range(dimensions)]
    scales = [max(v[i] for v in vectors) - min(v[i] for v in vectors)
              for i in range(dimensions)]
    if any(scale <= EPS for scale in scales):
        return False
    columns = [[(v[i] - centers[i]) / scales[i] for i in range(dimensions)] + [1.0]
               for v in vectors]
    target = [(point[i] - centers[i]) / scales[i] for i in range(dimensions)] + [1.0]
    equations = dimensions + 1
    signs = [-1 if value < 0 else 1 for value in target]
    columns = [[value * sign for value, sign in zip(column, signs)] for column in columns]
    target = [abs(value) for value in target]
    original_columns = len(columns)
    columns += [[float(i == j) for i in range(equations)] for j in range(equations)]
    costs = [0.0] * original_columns + [1.0] * equations
    basis = list(range(original_columns, len(columns)))
    for _ in range(1000):
        matrix = [[columns[j][i] for j in basis] for i in range(equations)]
        try:
            values = _solve(matrix, target)
            dual = _solve(list(map(list, zip(*matrix))), [costs[j] for j in basis])
        except ValueError:
            return False
        objective = _dot(values, [costs[j] for j in basis])
        if objective <= EPS and min(values) >= -EPS:
            weights = {j: value for j, value in zip(basis, values) if j < original_columns}
            return all(abs(sum(weight * columns[j][i] for j, weight in weights.items()) - target[i])
                       <= 1e-8 for i in range(equations))
        entering = next((j for j in range(len(columns)) if j not in basis
                         and costs[j] - _dot(dual, columns[j]) < -EPS), None)
        if entering is None:
            return False
        direction = _solve(matrix, columns[entering])
        possible = [(max(0.0, values[i]) / value, basis[i], i)
                    for i, value in enumerate(direction) if value > EPS]
        if not possible:
            return False
        _ratio, _variable, leaving = min(possible)
        basis[leaving] = entering
    # A numerical failure is conservative and never authorizes extrapolation.
    return False


def predict(model, parameters):
    """Predict only inside the convex hull of measured configurations."""
    if model.get("status") != "VALIDATED":
        return {"status": "MODEL_NOT_VALIDATED", "qualification": False}
    names = model["parameter_names"]
    if set(parameters) != set(names) or not all(_finite(parameters[name]) for name in names):
        raise ValueError("Exact finite parameter coordinates required")
    vector = [float(parameters[name]) for name in names]
    if not _inside_hull(vector, model["measured_coordinates"]):
        return {"status": "OUTSIDE_MEASURED_REGION", "qualification": False}
    features = _features(vector, model["terms"], model["centers"], model["scales"])
    phase_delta = {phase: _dot(features, model["coefficients"][phase]) for phase in PHASES}
    margins = model["validation"]["empirical_error_cp"]
    return {"status": "PREDICTED", "phase_delta": phase_delta,
            "delta_cp": mean(phase_delta.values()), "empirical_error_cp": dict(margins),
            "mean_empirical_error_cp": mean(margins.values()), "qualification": False}


def evaluate_feasibility(model, candidates, *, fit_limit=3, phase_limit=10):
    """Rank predicted CP feasibility, leaving all actual product gates intact."""
    if not _finite(fit_limit) or not _finite(phase_limit) or min(fit_limit, phase_limit) <= 0:
        raise ValueError("Positive finite policy margins required")
    evaluated = []
    for parameters in candidates:
        result = predict(model, parameters)
        record = {"parameters": parameters, "prediction": result, "feasible": False}
        if result["status"] == "PREDICTED":
            phase_risk = max((abs(result["phase_delta"][phase]) + result["empirical_error_cp"][phase])
                             / phase_limit for phase in PHASES)
            fit_risk = (abs(result["delta_cp"]) + result["mean_empirical_error_cp"]) / fit_limit
            record.update(risk=max(phase_risk, fit_risk), feasible=max(phase_risk, fit_risk) <= 1)
        evaluated.append(record)
    feasible = [record for record in evaluated if record["feasible"]]
    best = min(feasible, key=lambda r: (r["risk"], json.dumps(r["parameters"], sort_keys=True))) if feasible else None
    status = ("NEED_MEASUREMENTS" if model.get("status") != "VALIDATED" else
              "CANDIDATE_REQUIRES_MEASUREMENT" if best else "NO_VALIDATED_SOLUTION")
    return {"status": status,
            "selected": best["parameters"] if best else None, "candidates": evaluated,
            "qualification": False,
            "scope": "FIT CP prediction with TUNE, coverage, severe errors, mates, style and fresh confirmation still to be checked"}


def _rank(vectors):
    if not vectors:
        return 0
    matrix = [list(row) for row in vectors]
    row = 0
    for col in range(len(matrix[0])):
        pivot = max(range(row, len(matrix)), key=lambda i: abs(matrix[i][col]), default=row)
        if row >= len(matrix) or abs(matrix[pivot][col]) <= EPS:
            continue
        matrix[row], matrix[pivot] = matrix[pivot], matrix[row]
        divisor = matrix[row][col]
        matrix[row] = [v / divisor for v in matrix[row]]
        for other in range(row + 1, len(matrix)):
            multiplier = matrix[other][col]
            matrix[other] = [x - multiplier * y for x, y in zip(matrix[other], matrix[row])]
        row += 1
    return row


def _log_determinant(vectors, columns):
    # The fixed numerical ridge only ranks designs before full identification.
    matrix = [[sum(v[i] * v[j] for v in vectors) + (1e-8 if i == j else 0)
               for j in range(columns)] for i in range(columns)]
    score = 0.0
    for col in range(columns):
        pivot = max(range(col, columns), key=lambda i: abs(matrix[i][col]))
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        value = matrix[col][col]
        if abs(value) <= 1e-20:
            return float("-inf")
        score += log(abs(value))
        for row in range(col + 1, columns):
            fraction = matrix[row][col] / value
            for j in range(col + 1, columns):
                matrix[row][j] -= fraction * matrix[col][j]
    return score


def deterministic_design(points, bounds, *, limit=12, steps=None):
    """Select identifiable discrete experiments by rank and information gain.

    Bounds and parameter resolution are supplied by the measured application.
    Endpoints, centers and existing coordinate levels form the candidate set.
    No response outcome or reserved observation determines this design.
    """
    if type(limit) is not int or limit < 0 or not bounds:
        raise ValueError("Nonempty bounds and nonnegative design budget required")
    names = sorted(bounds)
    if len(names) > 5:
        raise ValueError("Identify at most five response factors at a time")
    steps = steps or {}
    levels, centers, scales = [], [], []
    for name in names:
        low, high = bounds[name]
        if not _finite(low) or not _finite(high) or low >= high:
            raise ValueError("Distinct finite response bounds required")
        step = steps.get(name)
        if step is not None and (not _finite(step) or step <= 0):
            raise ValueError("Positive finite parameter resolution required")
        def snap(value):
            if step is None:
                return float(value)
            index = max(0, min(int((high - low) // step), round((value - low) / step)))
            value = low + index * step
            return int(value) if float(value).is_integer() else value
        values = [low, (low + high) / 2, high]
        values += [p[name] for p in points if set(p) == set(names) and _finite(p[name])
                   and low <= p[name] <= high]
        levels.append(sorted({snap(value) for value in values}))
        centers.append((low + high) / 2)
        scales.append((high - low) / 2)
    existing = {tuple(float(p[name]) for name in names) for p in points if set(p) == set(names)}
    candidates = [tuple(vector) for vector in product(*levels) if tuple(vector) not in existing]
    terms = _terms(len(names), 2 if len(_terms(len(names), 2)) <= limit + len(existing) else 1)
    vectors = [_features(p, terms, centers, scales) for p in sorted(existing)]
    result = []
    for _ in range(min(limit, len(candidates))):
        ranked = []
        for point in candidates:
            design = vectors + [_features(point, terms, centers, scales)]
            ranked.append((_rank(design), _log_determinant(design, len(terms))))
        index = max(range(len(candidates)), key=lambda i: ranked[i])
        point = candidates.pop(index)
        vectors.append(_features(point, terms, centers, scales))
        result.append(dict(zip(names, point)))
    return result

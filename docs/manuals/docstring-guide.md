# Docstring guide (Sphinx-ready)

> **Who this is for:** every contributor **and every AI assistant** writing code in this repository.
> **AI assistants:** follow this guide literally whenever you create or modify Python code here.
> Do not use other docstring styles (Google, reST field lists, Epytext).

All Python code in `MomenTUM` is documented with **docstrings in NumPy style**. Sphinx
(extensions `autodoc` + `napoleon`) turns them into the documentation, and **Ruff enforces them in
CI** (rules `D`, convention `numpy`): a PR with a missing or malformed docstring fails the *Lint* step.

---

## 1. Mandatory rules

1. **Every module** (`.py` file, including `__init__.py`) starts with a docstring.
2. **Every class** has a docstring right below the `class` line.
3. **Every function and method** has a docstring right below the `def` line, **including private
   ones** (`_name`). Ruff cannot check private ones; reviewers do.
4. **Language:** English. **Quotes:** triple double quotes `"""`.
5. **First line (summary):** one sentence, one line, ending with a period.
   - Functions and methods: **imperative mood**: "Compute…", "Return…", **not** "Computes…".
   - Modules and classes: a noun phrase: "Lift model of a thin wing…".
6. **Blank line** after the summary, then the extended description if needed.
7. **Physical quantities:** always state the **unit (SI)**. Prefer the unit in the name too:
   `distance_m`, `velocity_mps`, `orientation_rad`, `time_s`. Time steps are integers named `*_step`
   (`time_step`, `goal_time_step`); one time step is `dt` seconds (0.1 s in the benchmarks).
8. **Frames and sign conventions:** state the reference frame, its axes and the sign of angles
   whenever a quantity depends on them (body vs. inertial frame, positive pitch up, ...).
9. **Types** go in the signature (type hints) **and** in the docstring sections.
10. **Explain the why:** for models, numerical methods and design choices, state the property that
    matters (assumption, order of accuracy, stability limit, which term dominates) in `Notes`, with
    the formula and its reference if useful.
11. **Keep it true:** if you change what a function does, update its docstring in the same PR.
12. **Docstrings, not `#` comments**, describe *what* something does. `#` comments only explain *how*
    a specific line works.

---

## 2. Section order (NumPy)

Use only the sections that apply, **always in this order**, with the underline exactly as long as
the title:

```text
Summary line.

Extended description.

Parameters
----------
Returns
-------
Yields
------
Raises
------
See Also
--------
Notes
-----
References
----------
Examples
--------
```

Format of each entry in `Parameters`, `Returns`, `Raises`, `Attributes`:

```text
name : type
    Description, indented 4 spaces. Unit if physical.
```

Optional parameters: `name : type, optional` and give the default value in the description.

---

## 3. Templates

### 3.1 Module
```python
"""Lift model of a thin wing in steady incompressible flow.

Implements the lifting-line estimate of the lift-curve slope; angles in radians,
forces in newtons.
"""
```

### 3.2 Function
```python
def time_to_goal_s(distance_m: float, velocity_mps: float, v_max_mps: float = 20.0) -> float:
    """Estimate the time needed to cover the remaining distance to the goal.

    Parameters
    ----------
    distance_m : float
        Remaining distance to the goal region, in metres.
    velocity_mps : float
        Current velocity of the ego vehicle, in m/s.
    v_max_mps : float, optional
        Maximum velocity of the motion primitives, in m/s. Default is 20.0.

    Returns
    -------
    float
        Lower bound of the remaining travel time, in seconds.

    Raises
    ------
    ValueError
        If ``v_max_mps`` is not positive.

    Notes
    -----
    Dividing by the maximum velocity keeps the estimate a lower bound of the
    true remaining time, so it is admissible for A* with a time-based path cost.

    Examples
    --------
    >>> time_to_goal_s(40.0, 10.0)
    2.0
    """
```

### 3.3 Function without parameters or return value
```python
def reset_statistics() -> None:
    """Reset the search counters (expanded and generated nodes) to zero."""
```

### 3.4 Class
```python
class WeightedHeuristic:
    """Weighted sum of heuristic terms, h(n) = sum_i w_i * m_i(n).

    Parameters
    ----------
    terms : dict[str, Callable[[Node], float]]
        Heuristic terms by name.
    weights : dict[str, float]
        Weight of each term (dimensionless).

    Attributes
    ----------
    last_values : dict[str, float]
        Value of each term for the last evaluated node (for analysis).
    """

    def __init__(self, terms: dict, weights: dict[str, float]) -> None:
        self.terms = terms
        self.weights = weights
        self.last_values: dict[str, float] = {}
```
Constructor arguments are documented **in the class docstring**, not in `__init__`.

### 3.5 Private helper (mandatory too)
```python
def _wrap_angle_rad(angle_rad: float) -> float:
    """Wrap an angle to the interval [-pi, pi).

    Parameters
    ----------
    angle_rad : float
        Angle to wrap, in radians.

    Returns
    -------
    float
        Equivalent angle in [-pi, pi), in radians.
    """
```

### 3.6 Dataclass
```python
@dataclass(frozen=True)
class SearchResult:
    """Outcome of one planning run on one scenario.

    Attributes
    ----------
    status : str
        One of ``success``, ``timeout``, ``not_found``, ``exception``.
    runtime_s : float
        Wall-clock planning time, in seconds.
    nodes_expanded : int
        Number of nodes taken from the frontier and expanded.
    """

    status: str
    runtime_s: float
    nodes_expanded: int
```

### 3.7 Test module
```python
"""Tests for the lift-coefficient model (momentum.aero.lift)."""


def test_lift_is_zero_at_zero_angle_of_attack() -> None: ...
```
Test functions do not need a docstring if their name says what they test; the **test module** does.

---

## 4. Common mistakes (and the Ruff code you will see)

| Mistake | Ruff code | Fix |
|---|---|---|
| Missing module docstring | `D100` / `D104` | Add a docstring at the top of the file / `__init__.py`. |
| Missing class docstring | `D101` | Add it below `class ...:`. |
| Missing function/method docstring | `D103` / `D102` | Add it below `def ...:`. |
| Summary does not end with a period | `D400` | End the first line with `.`. |
| Summary not in imperative mood ("Computes…") | `D401` | "Compute…". |
| No blank line after the summary | `D205` | Insert a blank line. |
| Section underline wrong length | `D409` | Dashes exactly as long as the title. |

Most of these are **not** fixed automatically: read the message and correct the docstring by hand.

---

## 5. Instructions for AI assistants

When writing or modifying Python code in this repository:
1. Add or update a **NumPy-style docstring** for **every** module, class, function and method you
   touch, including private helpers.
2. Follow the templates in Section 3 and the section order in Section 2 exactly.
3. State **SI units** for every physical parameter, attribute and return value.
4. For models and numerical methods, state the assumption or the reason for the design in `Notes`.
5. Document constructor arguments in the **class** docstring, not in `__init__`.
6. Before finishing, make sure `ruff check .` passes (rules `D`, convention `numpy`).

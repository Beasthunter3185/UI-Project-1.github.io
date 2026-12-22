# Orbital telemetry spec (version 1)

Status: used live by the dashboard's Stage tab (section 13). The files here also work on their own with sample data. Tokens/sec comes from the coordinator (see [Tokens/sec](#tokenssec)).

| File | Role |
|---|---|
| `orbital-geometry.js` | The mapper: API state in, geometry out. Pure, under 250 lines. All constants are in `P`. |
| `orbital-render.js` | Geometry to one list of primitives, then SVG markup or Canvas 2D. |
| `orbital-dust.js` | Optional seeded dust behind the stage. Decoration only. |
| `orbital-motion.js`, `orbital-chain.js` | Optional motion on top of the geometry (section 10). Pure. |
| `orbital-orbit.js`, `orbital-cloud.js` | Optional uneven orbit and dot cloud (sections 11 and 12). Pure. |
| `orbital-reference.svg` | Generated diagram. Rebuild with `node docs/orbital/build-svg.js`. |
| `orbital-reference.html` | Live Canvas version in the five-tab shell. Open it from disk; `?state=blocked&tab=dag&motion=0&dust=0` presets it. |
| `fixtures.js` | Invented sample states in the API's response shapes. |

`tests/test_orbital.py` checks the formulas numerically and fails if the SVG is stale.

Units are CSS px and radians. `y` points down, so angles grow clockwise. `clamp(x, lo, hi)` is the usual clamp.

## 1. Scale and layout

Stage `W x H`, `n` satellites (at most 8), index `i`.

```
k    = clamp(min(W, H) / 760, 0.62, 1.25)
phi_i = -pi/2 + 2*pi*i / n                      satellite 0 is at the top
S_i  = C + (Rx cos phi_i, Ry sin phi_i)
```

`Rx` and `Ry` are the largest radii that keep every orbit and caption on the stage. With `ex`, `ey`
the largest satellite half-extents (section 3), `lo = min(0, sin phi_i)` and `hi = max(0.58, sin phi_i)`:

```
floor = hub.outer + 50k
Rx = max(floor, W/2 - ex - 12)
Ry = max(floor, (H - 2(ey + 48 + 12)) / max(1, hi - lo))
then Rx <= 1.3 Ry, then Ry <= 1.3 Rx
C  = (W/2, H/2 - (hi + lo)/2 * Ry)              centres the occupied part, not the full ellipse
```

Text does not scale: 11 px minimum at every size. Supported from a 320 x 420 stage up.

Satellites sort by tier, then id. State is not part of the sort, so a node going offline never makes satellites swap places.

## 2. Hub and state rings

Core radius `34k`. Ring `q` (0 to 3) has radius `34k + 9k(q + 1)`. Each ring is `N` segments with duty `d`; segment `j` spans:

```
a0 = -pi/2 + 2*pi*(j + (1 - d)/2) / N
a1 = a0 + 2*pi*d / N
```

| Ring | State | N | d | Lit when active | Condition (first match wins) |
|---|---|---|---|---|---|
| 3 (outer) | BLOCKED | 12 | 0.50 | all | `run.stage == "BLOCKED"` |
| 1 | GATED | 2 | 0.78 | both | an open `schema_needs_approval` item for this run |
| 2 | RUNNING | 6 | 0.88 | through the current stage, `FAN_OUT` to `REACH` | `run.status == "running"` |
| 0 (inner) | IDLE | 1 | 1.00 | all | anything else |

All four rings are always drawn; inactive ones are faint. Position and segment count identify the state without colour.
GATED is only a display state: opening an action item never changes the run's stage.

## 3. Satellites and sub-loop orbits

Area follows tier weight `w`, so the radius is `r = 16k * sqrt(w)`:

| Tier | w | r at k = 1 | Source |
|---|---|---|---|
| `local-heavy` | 3.50 | 29.9 | node with `vram_mb >= 8192` |
| `free-cloud` | 1.56 | 20.0 | enabled provider |
| `local-light` | 1.00 | 16.0 | any other node |

The API has no tier field. The 8192 MB threshold is this spec's choice (`P.heavyVramMb`).

Sub-loop `j` (at most 4 per satellite) is a circular orbit seen at inclination 68 degrees, then rotated by `tau`:

```
a = r + (40 + 14j) k
b = a cos(68 deg) = 0.375 a
tau = 18 deg * cos(phi_i) - 6 deg

E(theta) = S + Rot(tau) (a cos theta, b sin theta)
half-width  = sqrt(a^2 cos^2 tau + b^2 sin^2 tau)
half-height = sqrt(a^2 sin^2 tau + b^2 cos^2 tau)
```

`theta` is the angle on the untilted circle, so constant `omega` is true constant speed in 3D.
The half with `sin theta < 0` is behind the satellite and is painted first.

### Angular velocity

`s` is rolling tokens/sec:

```
omega(s) = (2*pi/12) * min(1, log2(1 + s/10) / log2(1 + 200/10))     rad/s
```

| tok/s | 0 or unknown | 5 | 11 | 42 | 96 | 200 and up |
|---|---|---|---|---|---|---|
| Seconds per turn | still | 90 | 49 | 22 | 15 | 12 |

`omega` applies only when the satellite's chain **and** the sub-loop are active; otherwise it is 0.
Phase is integrated, so a rate change never makes an orb jump:

```
theta' = theta + omega * clamp(dt, 0, 0.1 s)    mod 2*pi
tail   = arc from theta - 2.4 * omega to theta  at most 72 degrees
```

The tail shows the same rate without motion.

### Tokens/sec

`tokens_per_sec` in `GET /nodes` and `GET /providers` is the rate over a window `Tw = 30 s`, computed by
`coordinator/usage.py`:

```
s(now) = (1/Tw) * sum( tokens * |[t0, t1] intersect [now - Tw, now]| / (t1 - t0) )
```

It is `null` when no measurable call falls in the window. Pass `null` through: the view shows "tok/s n/a" with a
still orb. Never estimate it. `rollingTps` in the mapper has the same formula but returns 0 once all its samples
have expired; prefer the server's value.

Usage arrives when a generation finishes, so a long job reads n/a while it runs and then shows its rate for up to 30 s.

## 4. Chain links

A link from `A` to `B` is a circular arc, because its arc length is exact and invertible in closed form.
With chord `c = |B - A|`, sagitta ratio `sigma`, `h = |sigma| c` and unit normal `n` (towards the bow):

```
R      = (c^2/4 + h^2) / (2h)
O      = (A + B)/2 + n (h - R)
length = 4 R atan(2h / c)
trim   = 2 R asin(d / (2R))                     arc removed so the end sits d px from A or B
P(s)   = O + R (cos t, sin t),  t = t_A -/+ (trim_A + s)/R
```

| Link | sigma | Trim |
|---|---|---|
| hub to satellite | 0.08 | `hub.outer + 3`, `r + 5` |
| `depends_on` | 0.16, bowed away from the hub | 3 px at an orbit, `r + 3` at a queued sub-loop |
| allowed range | 0.02 to 0.35 | |

Bead spacing for trimmed length `L` and target pitch `p`:

```
N       = max(1, round(L / (p * max(k, 0.8))))
spacing = L / N
s_i     = spacing * (i + f)      i = 0 .. N-1
f       = 0.5, or frac(flow/spacing + 0.5) on an active link, with flow moving at 14 px/s
```

| State | p | Bead | Line | Condition (first match wins) |
|---|---|---|---|---|
| offline | 20 | hollow, none in the middle 30% | broken | node not `online` |
| blocked | 16 | bar across the line | solid | a hosted sub-loop has a failed task |
| cooldown | 16 | first `progress` share filled, rest hollow | dashed | provider `cooldown_until` in the future, or `requests_in_window >= rpm` |
| active | 13 | filled, flowing outward | solid | a hosted task is `leased` |
| idle | 20 | hollow | solid | otherwise; reads "compute off" if `compute_enabled` is false |
| dependency satisfied | 14 | small, filled | solid | the dependency is done |
| dependency waiting | 14 | small, hollow | solid | not done yet |

`idle` is an addition to the four requested states: an online node with no lease needs one.

```
progress = clamp(1 - left / min(900, 30 * 2^(consecutive_429 - 1)), 0, 1)
```

This mirrors `limits.py`. `GET /limits` does not return the original wait, so after a `Retry-After` header
the bead fill is approximate. The seconds in the caption are exact.

## 5. Sub-loops, hosts and the queue ring

- A task belongs to `payload.sub_loop_id`, else its parent's, else `main`.
- Sub-loop state: any failed task is `blocked`, any leased is `active`, all done is `done`, else `queued`.
- Host: the task's `provider_id`, else `claimed_by`.
- Sub-loops with no host sit on the dashed queue ring, spread through the gaps between satellites so they never land
  on a hub link. Its radii are `max(0.58 Rx, hub.outer + 14)` and `max(0.58 Ry, hub.outer + 40)`.
- Before approval, planned sub-loops come from `GET /runs/{id}/loop-schema`, all on the queue ring.
- Anything over the caps is counted in `scene.hidden`. The host must show that count.

## 6. Mapper contract

```js
const scene = Orbital.mapState(input, { width, height, clock, reducedMotion });
clock = Orbital.advance(clock, scene, dtSeconds);    // start with { flow: 0, theta: {} }
```

| Input | From |
|---|---|
| `now` | Unix seconds, from the caller; the mapper never reads a clock |
| `run` | `GET /runs/{id}`, including `tasks` |
| `nodes`, `providers`, `limits`, `actionItems` | `GET /nodes`, `/providers`, `/limits`, `/action-items` |
| `schema` | the `schema` field of `GET /runs/{id}/loop-schema` |
| `tps` | `{ node_or_provider_id: tokens_per_sec }` from `GET /nodes` and `/providers`; may be null |

The same input and view always give the same scene. `/events/stream` has no replay, so refetch after reconnecting.

**Reduced motion.** With `reducedMotion: true`, `advance` returns the clock unchanged and beads do not flow. Shapes, tails
and captions still show every state. The page follows `prefers-reduced-motion` live, and stops
requesting frames when motion is off, the tab is hidden or another view is open.

## 7. Five-tab shell

| Region | Below 900 px | 900 px and up |
|---|---|---|
| Header | 48 px plus the top safe area: run topic, hub state | same |
| Content | fills the rest, scrolls on its own | same |
| Tabs | bottom bar, 5 equal columns, 56 px plus the bottom safe area | 160 px left rail, 44 px rows |

| Tab | Shows | Reads | Actions when wired |
|---|---|---|---|
| Stage | orbital view, then the same facts as a text list | everything in section 6 | none |
| Nodes & Tok/s | rate per node, requests in window, pool slots | `/nodes`, `/limits` | `POST /nodes/{id}/compute` |
| DAG & Loops | sub-loop, dependencies, state, host | `/runs/{id}`, `/loop-schema` | none |
| Deploy | run presets, compute state | `/providers`, `/nodes` | `POST /runs` |
| Alerts | open action items; the tab label has the count | `/action-items` | approve or reject a plan, dismiss others, `POST /runs/{id}/unblock` |

"Deploy" is read here as starting a run and choosing where it executes. The reference page is read-only: it sends no requests.

- Tabs are text only. Selection shows as weight plus a 2 px rule, not colour alone.
- Tabs use `role="tablist"`, arrow keys and visible focus. Touch targets are at least 44 px.
- System font only. No images, gradients, filters or external files.
- Server strings go in with `textContent` or as escaped SVG text.

## 8. Colour

All tokens are in `OrbitalRender.T`; the HTML page reads them from there. Colour always repeats something already shown by
shape and text.

| Use | Value |
|---|---|
| Background / panel / hairline | `#0c0a09` / `#15110e` / `#3a2f26` |
| Text / secondary text | `#ece3d2` / `#b5a996` |
| Orbit lines | `#75675a` |
| Hub core, selected tab | `#d8a657` |
| Decoration only: core hairline, some dust | `#d98f7a` |

| State | Value | Also shown by |
|---|---|---|
| GATED | `#ffd166` | two long arcs |
| RUNNING, active | `#7ad3df` | six segments; filled, flowing beads |
| Cooldown / 429 | `#9a6a12` | dashed line, part-filled beads, seconds left |
| BLOCKED | `#ff6b5e` | twelve ticks; bars across the chain |
| IDLE, idle | `#8a94a3` | full thin ring; hollow beads |
| Offline | `#5f6470` | broken chain, dashed outline |
| Done / queued and waiting | `#b5a996` / `#8b7f70` | filled / hollow |

The five main states (offline is a darker idle, told apart by its broken chain) were checked as a set on this
background: worst pair OKLab distance 9.7 with simulated colour blindness (target 8) and 16.9 with normal vision
(floor 15). Copper or brass for RUNNING fails that check, because it sits too close to cooldown and blocked, so live
work is the one cool accent. Recheck the whole set before changing any one value.

## 9. Dust halo (optional decoration)

`OrbitalDust.dust(scene, { seed, time })` returns dots to pass as the second argument of `OrbitalRender.primitives`. Leave it
out and nothing is drawn. **It carries no data**: no state or rate affects it.

```
n     = clamp(round(W H / 3700), 90, 160)
rho_i = 1 + 0.42 sqrt(-2 ln u) cos(2 pi v)                    normal, centred on the queue ring
t_i   = 2 pi * 0.6180 i + 0.012 (0.5 + pace_i) * time         rad; one turn takes 6 to 17 minutes
pos_i = C + rho_i (Qx cos t_i, Qy sin t_i)
r_i   = 0.6 + 1.6 size_i^2                                    0.6 to 2.2 px
op_i  = (0.08 + 0.10 glow_i) * min(1, inset / 24)             at most 0.18, fading out at the stage edge
```

`u`, `v`, `size`, `glow` and `pace` come from a seeded mulberry32 generator (default seed 7), so the same inputs give the same
dots. `time` is `clock.flow / 14`, which stops with the clock, so reduced motion freezes the dust as well.

## 10. Motion layer

`OrbitalMotion.step(state, scene, options)` advances the motion and `pose(scene, state, options)` returns the scene in screen px,
ready for `OrbitalRender.primitives`. Both are pure and sit on top of the mapper, which does not change. With `still: true`
(reduced motion, Motion switched off, or old data) positions are exactly those of the scene it was given and focusing is a cut.

```
bob_i(t)  = (sum a sin(w t + phase_i), same for y)            always under 3 px; none when offline; captions stay put
dust      = C + (1 + 0.02 sin 0.5 t)(p - C)                   the state rings do not breathe
camera    x, y, zoom: critically damped spring, 6 /s, solved exactly, so it cannot overshoot from rest or blow up
zoom      = clamp(what fits the orbit and caption in the space the inspector leaves, 1.15, 2.6)
shroud    3 arcs, duty 0.68, 0.12 rad/s * (1 - focus)         hairline colour only: never a state
dot       one per focused satellite, at omega rad/s           omega from section 3
```

**Chains** (`orbital-chain.js`). Only the ripple is simulated: twelve Verlet values per hub link, each a distance in px from the
section 4 arc, with both ends held at zero.

```
w_i'' = 200 (w_{i-1} + w_{i+1} - 2 w_i) - 6 w_i               3% damping per step, |w| <= 7 px
steps = fixed 1/60 s; at most 0.05 s per frame; the drawn shape is blended between the last two steps
point = arc(s_i) + normal * w_i + bob * (3u^2 - 2u^3)         u = s_i / length
```

The bob and the orbit are added when drawing, so a moving satellite never pulls on the simulation, and the picture does not depend
on the frame rate. A change of state sends one ripple. Offline chains are two pieces with the middle 30% missing.
Bead shapes are the mapper's.

**Rates.** Beads, orbs and the focus dot move only when tokens/sec was measured. Null or zero holds them still, and the
text says "tok/s n/a" for null. A rate arrives when a call finishes and lasts 30 s, so a long call is still while it runs.
The dot cloud (section 12) is the one exception.
While a satellite is focused its sub-loop orbs dim and stop, because the rate belongs to the node and not to one sub-loop.

## 11. Uneven orbit with depth

`OrbitalOrbit.arrange(state, scene, { dt, hold, still })` returns `{ state, scene }`: the mapper's scene with its satellites, links,
queue and dependency arcs moved. It is pure and leaves the mapper's scene as it was. The reference SVG and page show the plain mapper.

```
gap_i  = (2 pi / n) (1 + d_i)        d from a golden-ratio sequence, mean 0, smallest -0.3 (50.4 degrees for five)
angle  = slot_i + turn               one shared turn in 8 minutes, so the gaps never close
z      = sin(angle)                  1 is nearest, at the bottom of the stage
scale  = 1 + 0.08 z                  opacity 0.8 to 1; captions keep full opacity
```

- **Below 600 px** there is no turn, only a sway of 10 degrees either way in 60 s. The smallest gap is 88% of an even one and opacity
  stays above 0.9. With 7 or 8 satellites the sway is 2 degrees and the gaps almost even, because the captions need the room.
- `guide` is null: no perimeter ring. The dashed queue ring is drawn only while a sub-loop waits.
- Satellites are drawn far to near, then all captions. Captions change sides by fading out and in.
- `hold` (0 to 1) stops the turn while a satellite is focused.
- Joins and layout changes glide on a critically damped spring (2.4 /s). A resize, or `still`, goes straight to the end.
- A link keeps its bead count while its length changes, within 0.7 to 1.45 of the usual spacing.
- A dependency arc meets an orbit on the side facing its other end, and changes its bow only when the other side is clearly right.

## 12. Tokens/sec dot cloud

`OrbitalCloud.step(state, scene, { now, at, dt, still })` and `dots(state, satellite, k)`. `now` is a real clock and `at` is when the
rates were fetched on that clock.

```
held   = highest rate measured in the last 30 s
count  = min(round(held), 48, 120 / satellites with dots)     half as many below 600 px: at most 24 each, 60 in all
speed  = omega(held)                                          section 3
after 30 s without a measurement: count and speed both times 1 - (idle - 30) / 20
```

- A reading counts while the satellite is active, or when the rate went up. The server's rate falls on its own as a finished call
  leaves its 30 s window, so a falling rate alone is not slower work and removes no dots until 30 s have passed.
- Dots come at 12 /s and go at 6 /s, each growing or fading over 0.6 s. An offline satellite loses its dots in about 3 s.
- After more than 2 s without a frame (hidden tab) the settled cloud is shown at once.
- Without motion the cloud is not drawn. In focus it fades into the single dot.
- **The cloud is a trace of recent work, not a reading.** It can show dots while the rate is null. It is a little dimmer then,
  and no text is ever taken from it: labels come from the API alone.

## 13. In the dashboard

`dashboard/server.py` serves the mapper, renderer, dust, motion, orbit and cloud modules straight from this directory. `dashboard/stage.js`
builds the mapper's input from the live API, `stage-view.js` draws it and `inspector.js` shows the focused satellite. They
follow the shell in section 7, with these additions:

- A sticky run bar holds the run's name and state, New run, Unblock (only while BLOCKED) and Stop PC work.
- Clicking a satellite, or its row in the list, focuses it. Empty space, the hub, Back or Esc returns to the overview.
- Motion, Dust and Shrouds are remembered switches.
- Cooldown seconds count from `now` in `GET /limits`, so the browser's clock does not matter.
- Drawing is capped at about 30 frames a second. It stops for reduced motion, Motion off, a hidden page or tab, and lost
  connections.

# Spider mission worker

The spider has a dedicated mission queue in Rhizome. An empty eligible queue gives the robot a standing objective to improve its map. The Mac LM Studio Qwen3.5-9B model chooses a short sequence of observation-backed actions. Biome's BPMN engine owns the queue decision, model invocation, physical step, feedback check, mission completion and timing.

**Staged for review.** The three definitions can be imported in the order below. Importing them creates no process instance, subscription, worker enrollment or robot session. The site activation record `spider.mission.activation` is disabled. Activation requires a subsequent explicit instruction from the owner.

| Native process | Responsibility |
| --- | --- |
| [spider.mission.gait](gait.bpmn) | Open one fenced spider session, check current authority and directional clearance, request one counted gait, verify its stop and release. |
| [spider.mission.turn](turn.bpmn) | Read the metric world and stream observations, consult the Mac model, recheck the objective, compare map evidence and checkpoint the active map. |
| [spider.mission.worker](worker.bpmn) | Admit one unique wake, select a mission or map exploration, verify mission criteria, park uncertain effects and schedule the successor. |

```mermaid
flowchart TD
    Q{"Eligible spider mission?"}
    Q -->|Yes| M["Use goal and criteria"]
    Q -->|No| F["Explore or revisit"]
    M --> O["Read pose, range and map"]
    F --> O
    O --> P["Mac Qwen proposes actions"]
    P --> G{"Current mission and clear step?"}
    G -->|Yes| A["Walk one gait and observe stop"]
    G -->|Hold or observe| C["Measure and checkpoint"]
    A -->|Verified| C
    A -->|Unknown effect| R["Reconcile original action"]
    R -->|Resolved| Q
    C --> E{"Mission criteria observed?"}
    E -->|Yes| D["Complete Rhizome mission"]
    D --> Q
    E -->|Continue| Q
```

## Queueing a mission

Create a task in project **Spider missions**, place it in **Queue**, and give it a goal and observable completion criteria. Each nonblank line of the Rhizome completion criteria field is one criterion. The title and notes carry the instructions. The bridge selects an eligible task by priority, then board position, then ID. It follows all queue pages and resolves dependencies. An incomplete queue read triggers a timed retry. Creating a task during staging only records intent.

For example, a task titled *Inspect the kitchen threshold* might require a timestamped observation at the named threshold and a durable checkpoint of its map. The observation adapter must be able to verify each criterion against the current mission. A criterion that lacks evidence stays open. The worker rechecks the exact task revision after inference and before a gait. A newly prioritized task can take over at the next gait boundary.

## Walking and mapping

The observation binding consumes the persistent spider `robot.vision.stream:1` feed and its revision-pinned metric map. It keeps image bytes and the full grid on the host. The planner receives the world, pose, quality, available sensor observations, named places, recent outcomes and a bounded set of reachable candidates. A breadth-first search uses the mapper's swept-body clearance, known free cells and current body-frame directions. It includes newly visible frontiers, uncertain areas, loop-closure candidates and named destinations. BNO085, sonar, LiDAR and camera observations must retain their individual readiness and provenance.

The text-only call uses the discovered `agent.lmstudio.delegate:1` resource and fixes `model=qwen3.5-9b` and `coding=false`. Qwen may choose observation, a hold, or up to three candidate IDs. Only the first step can reach the actuator. A fresh observation, the same objective and current certified clearance are required again at dispatch. The only gait choices are forward, backward, shift left and shift right. The proposed starting limits are one gait, six seconds and 0.12 m. The spider provider continues enforcing its live scan, localization, custody and stop checks during execution.

The firmware's gait count and observed stopped state verify motion. A fresh post-action frame and the same map, pose epoch and region support map comparisons. A coverage gain, reduced uncertainty or a confirmed loop closure can trigger a checkpoint. Range-world and local-map revision numbers have different meanings and are recorded separately. The last eight turn summaries inform the next choice. A lost acknowledgement parks the original turn. Recovery checks the original session, generation and receipt before reserving another turn.

A ready worker waits for a mission/control signal or a two-second BPMN timer between turns. Degraded observation and reconciliation use thirty-second timers. These are wake delays, and model, sensor and hardware latency add to the cycle time. The engine starts a fresh bounded process for each reserved successor.

## Bindings for live enrollment

| Binding | Implementation and commissioning requirement |
| --- | --- |
| Rhizome | `RhizomeQueue` uses the existing `list_work` and revision-checked `update_work` operations. Attach an authenticated site transport to the dedicated project. |
| `robot.mission.queue:1` at `spider.mission.queue` | `Activities.queue` with a durable `TurnLedger`. Inputs are `action:str` and `data:obj`. The provider returns `{"result": ...}`. Pass the provider operation ID on every call. Share this ledger with the observation handler. |
| `robot.mission.observation:1` at `spider.mission.observations` | `Activities.observation` with the same envelope. Bind `ObservationCache` to the spider stream and the full, certified local grid in the current surveyed world. The first world page identifies the world; it does not establish full route coverage. Supply identity-matched original-effect lookup and mission-specific criterion receipt resolvers. |
| Owner and world | Bind `owner_grant` to the site knowledge read and the enrolled owner and site identities. An authorized live grant must name the spider, surveyed world and surveyed movement bounds. |
| Existing Biome capabilities | The XML pins the spider vision and session resources and the Mac LM Studio route observed during staging. Recheck these resource identities and the firmware's counted-gait feedback before the first live run. |

The domain code has no scheduler and starts no services. The live socket projection, credentialed Rhizome transport, receipt resolvers and provider offers require site wiring and qualification. After explicit activation, an exact-topic subscription on `user.spider.mission.turn` feeds the root model. Enrollment initializes turn zero for the new grant revision and supplies one initial wake. Subsequent turns come from BPMN. The disabled record, absent enrollment and absent subscription are deliberate staging conditions.

## Offline verification

From the repository root run `python -m unittest discover -s integrations/spider_mission/tests -v`. The suite imports and pins all three graphs in a temporary Biome SQLite store and drives the normal process engine. Fixture transports supply model and device replies. It exercises queue priority, preemption during inference, dormant entry points, feedback, stale observations, checkpoint evidence, duplicate wakes, and original-effect reconciliation.

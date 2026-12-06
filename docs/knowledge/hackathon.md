# The hackathon and the branches

## NS27 Arctic Express

[NS27 Arctic Express](https://iterate.inc/arctic-express-hackathon) (hosted on the Iterate platform) started on 3 December 2026 with a one-day Ground Hack at Startup Sauna in Espoo: about 200 participants in teams of three or four, building from scratch between 09:30 and 18:00 EET. The rules allowed no prior commits. The main track asked for a product built on **Keenable** (web search for agents) and **Creem** (payments, merchant of record), judged on technical execution, the integration of both tools, business logic, creativity and the demo, 20 points each. Pitch and demo had 1:30 together, then 1:30 of questions.

Forty participants went on: a train from Helsinki to Kaamos Lodge in Lapland on 4 December with an eight-hour build on board and pitches in the evening, then a day with partners and investors, back in Helsinki on 6 December.

**Team** (TUM): Julian Worn ([JuliGH6](https://github.com/JuliGH6)), Daniel Antala, Francisca Vaz and Ángel Haro Solís.

**Result.** The team passed the Ground Hack and built on the train. It did not place in the top three, and it made its first sale during the trip.

## The idea

Small businesses pay large-model prices for narrow, repetitive tasks (sorting tickets, extracting fields, routing emails) and send their data to a third party to do it. A small model fine-tuned on one task can match a large model on that task, cost far less per request and run on the business's own hardware. Fine-tuning, though, takes data, GPUs and know-how that such a business does not have. MomenTUM sells the fine-tuning as a product: describe the task, confirm three examples, pay a fixed price, download the model. The slogan: *for every big problem, a small model*.

Each sponsor tool has a role it cannot be removed from: Keenable finds the real-world data the model is trained on, Creem takes the payment and splits it among the parties that do the work (Verda for compute, Boat for hosting, the platform), Verda provides both the planning model and the GPUs, and Boat hosts the backend that the GPU workers call back to.

## How the branches fit together

The team worked in parallel branches of [JuliGH6/MomenTUM](https://github.com/JuliGH6/MomenTUM). The history is almost linear: each branch contains the previous one. On 6 December `main` was 51 commits behind the newest branch.

| Branch | Ahead of the old `main` | What it added | In today's `main` |
|---|---|---|---|
| `feat/verda-slm-forge` (PR #1) | — | the first autonomous fine-tuning studio ("VerdaForge") | yes |
| `Neon-attempt` | 0 (7 behind) | Kimi-supervised live Verda training, sample I/O confirmation, Creem fixed-price checkout, real-data curation; merged into `main` as "Neon-v2" | yes |
| `frontend-development` | 0 | identical to the old `main` (the sprint plan for three roles) | yes |
| `new-front-end` | 42 | metered checkout, pipeline recovery, verified adapter delivery, at most one retrain, the Boat and Pages releases | yes |
| `feature/pipeline-optimization` | 44 | prices of $5, $20 and $50; live tier prices and hosting availability | yes |
| `realpayments` | 46 | live Creem payments; removal of the "Fill sample brief" shortcut | all but its last commit |
| `feature/new-site-frontend` | 48 | Daniel's new website at `/`, merged with `realpayments` | yes |
| `new-site-frontend-test-payment-and-API` | 51 | the new site with Creem **test** checkout, the prepaid Marketplace API, documentation | yes: `main` starts from here |

Two branches overlapped without conflicting:

- `realpayments` required **live** Creem payments; the last branch went back to the **test** store so that anyone could try the product without being charged. The test store is what `main` keeps.
- The last commit of `realpayments` (`8f84dc0`) removed the "Fill sample brief" button from the old wizard. It is not in `main`: a portfolio repository is better with the shortcut.

Every old branch remains in the team repository [JuliGH6/MomenTUM](https://github.com/JuliGH6/MomenTUM), so every commit stays reachable.

## After the event

The sponsor credits expired and the Boat sandbox that hosted the backend was deleted; the Cloudflare Pages site still loads the old wizard but its backend is gone. The work after 6 December, in this fork:

1. **Tests.** Fifteen tests had been failing since `new-front-end`: the code had become fail-closed (it rejects incomplete provider output, needs an explicit CUDA image and a configured Creem key) and the fixtures had not followed. The fixtures now return the full contracts; one new test checks that an unlisted CUDA image never reaches Verda.
2. **Keenable keyless.** The client uses Keenable's documented public endpoints again when no key is set.
3. **Local mode.** Planning with Ollama or Anthropic, a simulated checkout and the worker as a local process, with a real CPU training test in CI ([local mode](../manuals/local-mode.md)).
4. **Repository.** The package moved to `src/momentum`, with ruff, a CI workflow, this documentation and a paper-style report in `report/`.

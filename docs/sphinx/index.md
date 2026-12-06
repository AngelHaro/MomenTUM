# MomenTUM documentation

MomenTUM fine-tunes a small language model for one task from a plain-language brief: it plans the model, takes the payment, curates a dataset from real sources, trains a LoRA adapter on a GPU worker and delivers the weights. Built at the NS27 Arctic Express hackathon (December 2026).

- **Manuals:** run it locally, develop it, and how it was deployed at the event (`docs/manuals/`).
- **Knowledge:** the architecture, one specification per stage of a run, and the history of the project (`docs/knowledge/`).
- **API reference:** generated from the docstrings of `momentum`; it always matches the code.

```{toctree}
:maxdepth: 2
:caption: Manuals

/manuals/local-mode
/manuals/development
/manuals/cloud-deployment
/manuals/docstring-guide
```

```{toctree}
:maxdepth: 2
:caption: Knowledge

/knowledge/README
/knowledge/architecture
/knowledge/spec/README
/knowledge/spec/2.1-planning
/knowledge/spec/2.2-pricing-and-checkout
/knowledge/spec/2.3-data-curation
/knowledge/spec/2.4-training-and-supervision
/knowledge/spec/2.5-delivery
/knowledge/spec/2.6-marketplace-api
/knowledge/hackathon
/knowledge/agent-constitution
/knowledge/backend-delivery-handoff
/knowledge/sprint-plans/01-backend-and-model-delivery
/knowledge/sprint-plans/02-frontend-and-browser-qa
/knowledge/sprint-plans/03-interface-design-and-visual-qa
```

```{toctree}
:maxdepth: 3
:caption: API reference

api/index
```

# Architecture Document Design

**Date:** 2026-02-26
**Status:** Approved

## Decision

Single layered architecture document covering all agents, tools, and subsystems. Approach A (top-down layers) selected over hub-and-spoke (B) and narrative walkthrough (C).

## Audience

Both new contributors and external integrators.

## Format

- Mermaid diagrams for visual data flow
- Full tool/action reference with parameters, types, and defaults
- 11 sections: Overview, Agent, Tools, Browser Session, Watchdogs, DOM, LLM, Events, MCP, API Server, CLI

## Output

`docs/architecture.md`

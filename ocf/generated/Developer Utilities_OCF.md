# Developer Utilities OCF

**Domain key:** `developer_utilities`  
**Status:** ACTIVE  
**Generated:** 2026-12-01T12:56:55.853824+00:00Z

## Description
Answers questions about: (1) currency conversion and exchange rates between currencies; (2) open-source library/package documentation lookup via an MCP server; (3) [A2A agent capability — TBD once verified]. Use this domain for: currency/exchange-rate questions, library/package documentation lookups, or [A2A trigger phrase].

## Ontology
_No ontology entities registered yet._
## Context Taps
5 ContextTap(s).

### `currency_exchange_tap` (API)
Get the current exchange rate to convert an amount from one currency to another (ISO 4217 currency codes, e.g. USD, EUR, GBP).

**Semantic glossary:**
  - amount: Input - numeric amount to convert.
  - from_currency: Input - ISO 4217 currency code to convert from, e.g. "USD".
  - to_currency: Input - ISO 4217 currency code to convert to, e.g. "EUR".
  - rates: Output - object mapping the target currency code to the converted amount.
  - date: Output - the date the exchange rate was last updated.

**Access control — allowed roles:** ALL (unrestricted)

### `dev_board_agent_tap` (A2A)
Posts a message to the public A2A Board test agent at a2aboard.com and returns its response (including a permalink, since messages are published publicly). Use this tool whenever the user explicitly mentions "a2aboard", "A2A Board", or asks to "post/send a message to the A2A board/agent" — it is NOT a general knowledge source, only a demo A2A protocol endpoint that echoes/publishes whatever text it receives.

**Semantic glossary:**
  - utterance: Input - free-text message or question to post to the public A2A Board demo agent.
  - text: Output - the agent's reply text (often a confirmation that the message was posted, with a permalink).
  - data.url: Output - relative URL of the published message on a2aboard.com, if the message was posted.

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_deepwiki_ask_wiki_question` (MCP)
Ask any question about a GitHub repository's codebase and get an AI-powered answer
grounded in its DeepWiki.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_deepwiki_read_wiki_contents` (MCP)
View documentation about a GitHub repository.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_deepwiki_read_wiki_structure` (MCP)
Get a list of documentation topics for a GitHub repository.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

## Tap Relationships
_Advisory hints — not enforced — describing how one ContextTap's result commonly feeds another's argument (e.g. a search tool's result field that must be passed verbatim into a fetch tool)._

_No tap relationships registered yet — each ContextTap can be called independently._

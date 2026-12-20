# Public Information Services OCF

**Domain key:** `public_info_service`  
**Status:** ACTIVE  
**Generated:** 2026-12-01T12:56:55.841731+00:00Z

## Description
Answers questions about: (1) current weather conditions and forecasts
for any location (temperature, wind speed) by latitude/longitude;
(2) book search by title, author, or topic keyword via Open Library
(returns title, author, publish year); (3) country reference facts
(capital, currency, official languages) by ISO country code;
(4) Microsoft technical documentation search, full-article fetch, and
code sample search via Microsoft Learn; (5) a simple greeting/hello
exchange via an external A2A demo agent. Use this domain for: weather
questions, book/author/reading recommendations, country/geography
facts, "how do I use X Microsoft technology" documentation questions,
or greeting/hello requests.

## Ontology
### Location
A geographic place identified by latitude/longitude coordinates. Used to answer "what's the weather in <place>" style questions.

Relationships:
- has current weather conditions (temperature, wind speed) via weather_lookup_tap

### Book
A published book, identified by title, author, or topic keyword, catalogued by Open Library.

Relationships:
- written by an Author
- searchable by title/author/keyword via book_lookup_tap

### Country
A sovereign nation identified by its ISO 3166-1 alpha-2 country code (e.g. "BR", "JP"), with reference facts: native name, capital, currency, official languages.

Relationships:
- has one or more official Languages
- looked up by ISO country code via country_lookup_tap

### TechnicalDocumentation
Microsoft product documentation, API references, and code samples (Microsoft Learn), searchable by product/technology/topic name.

Relationships:
- searched via mcp_microsoft_learn_microsoft_docs_search
- fetched in full via mcp_microsoft_learn_microsoft_docs_fetch
- code examples found via mcp_microsoft_learn_microsoft_code_sample_search

## Context Taps
7 ContextTap(s).

### `weather_lookup_tap` (API)
Get current weather conditions (temperature, wind speed) for a location given its latitude and longitude.

**Semantic glossary:**
  - latitude: Input - decimal latitude of the location to look up (e.g. 48.8566 for Paris).
  - longitude: Input - decimal longitude of the location to look up (e.g. 2.3522 for Paris).
  - current.temperature_2m: Output - current air temperature in Celsius at 2 meters above ground.
  - current.wind_speed_10m: Output - current wind speed in km/h at 10 meters above ground.

**Access control — allowed roles:** ALL (unrestricted)

### `book_lookup_tap` (API)
Search for books by title, author, or keyword using Open Library's catalog. Returns title, author name(s), and first publish year.

**Semantic glossary:**
  - query: Input - free-text search term: book title, author name, or topic keyword.
  - docs[].title: Output - the book title.
  - docs[].author_name: Output - list of author name(s) for the book.
  - docs[].first_publish_year: Output - the year the book was first published.

**Access control — allowed roles:** ALL (unrestricted)

### `country_lookup_tap` (GRAPHQL)
Get reference facts for a country (capital, currency, official languages, flag emoji) by its ISO 3166-1 alpha-2 country code.

**Semantic glossary:**
  - code: Input - ISO 3166-1 alpha-2 country code, e.g. "BR" for Brazil.
  - country.name: Output - the country's common English name.
  - country.native: Output - the country's name in its own native language.
  - country.capital: Output - the country's capital city.
  - country.currency: Output - the ISO 4217 currency code used by the country.
  - country.languages: Output - list of official languages, each with a code and name.

**Access control — allowed roles:** ALL (unrestricted)

### `greeting_agent_tap` (A2A)
Delegates a greeting/hello request to an external "Hello World" A2A demo agent — useful for testing A2A integration end-to-end.

**Semantic glossary:**
  - utterance: Input - free-text greeting/message to send to the external A2A demo agent.
  - text: Output - the agent's reply text, echoing back an acknowledgement of the greeting.

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_microsoft_learn_microsoft_docs_search` (MCP)
Search official Microsoft/Azure documentation to find the most relevant and trustworthy content for a user's query. This tool returns up to 10 high-quality content chunks (each max 500 tokens), extracted from Microsoft Learn and other official sources. Each result includes the article title, URL, and a self-contained content excerpt optimized for fast retrieval and reasoning. Always use this tool to quickly ground your answers in accurate, first-party Microsoft/Azure knowledge.

## Follow-up Pattern
To ensure completeness, use microsoft_docs_fetch when high-value pages are identified by search. The fetch tool complements search by providing the full detail. This is a required step for comprehensive results.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_microsoft_learn_microsoft_code_sample_search` (MCP)
Search for code snippets and examples in official Microsoft Learn documentation. This tool retrieves relevant code samples from Microsoft documentation pages providing developers with practical implementation examples and best practices for Microsoft/Azure products and services related coding tasks. This tool will help you use the **LATEST OFFICIAL** code snippets to empower coding capabilities.

## When to Use This Tool
- When you are going to provide sample Microsoft/Azure related code snippets in your answers.
- When you are **generating any Microsoft/Azure related code**.

## Usage Pattern
Input a descriptive query, or SDK/class/method name to retrieve related code samples. The optional parameter `language` can help to filter results.

Eligible values for `language` parameter include: csharp javascript typescript python powershell azurecli al sql java kusto cpp go rust ruby php

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_microsoft_learn_microsoft_docs_fetch` (MCP)
Fetch and convert a Microsoft Learn documentation webpage to markdown format. This tool retrieves the latest complete content of Microsoft documentation webpages including Azure, .NET, Microsoft 365, and other Microsoft technologies.

## When to Use This Tool
- When search results provide incomplete information or truncated content
- When you need complete step-by-step procedures or tutorials
- When you need troubleshooting sections, prerequisites, or detailed explanations
- When search results reference a specific page that seems highly relevant
- For comprehensive guides that require full context

## Usage Pattern
Use this tool AFTER microsoft_docs_search when you identify specific high-value pages that need complete content. The search tool gives you an overview; this tool gives you the complete picture.

## URL Requirements
- The URL must be a valid HTML documentation webpage from the microsoft.com domain
- Binary files (PDF, DOCX, images, etc.) are not supported

## Output Format
markdown with headings, code blocks, tables, and links preserved.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

## Tap Relationships
_Advisory hints — not enforced — describing how one ContextTap's result commonly feeds another's argument (e.g. a search tool's result field that must be passed verbatim into a fetch tool)._

- `mcp_microsoft_learn_microsoft_docs_search` → `mcp_microsoft_learn_microsoft_docs_fetch`: Use the exact contentUrl string from a search result item (results[].contentUrl) as the fetch tool's url argument. Copy it VERBATIM, including any #fragment anchor — do not shorten, normalize, or strip the URL, or the fetch will return nothing.

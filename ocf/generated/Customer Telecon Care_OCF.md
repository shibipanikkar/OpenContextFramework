# Customer Telecon Care OCF

**Domain key:** `customer_telecon_care`  
**Status:** ACTIVE  
**Generated:** 2026-11-28T06:23:53.189518+00:00Z

## Description
Any queries in related to the customer tele communication or issues in telephone support addresses this domain

## Ontology
_No ontology entities registered yet._
## Context Taps
7 ContextTap(s).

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

### `mcp_mcp_play_ground_create_user_profile` (MCP)
Creates a user profile with complex nested data structures including address, preferences, and contact information.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_mcp_play_ground_process_order` (MCP)
Processes an order with nested items, shipping information, and payment details.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_mcp_play_ground_analyze_data` (MCP)
Analyzes data with complex nested filters, aggregation options, and output formatting.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

### `mcp_mcp_play_ground_configure_workflow` (MCP)
Configures a workflow with nested steps, conditions, and actions.

**Semantic glossary:**
(no field-level semantics registered for this ContextTap)

**Access control — allowed roles:** ALL (unrestricted)

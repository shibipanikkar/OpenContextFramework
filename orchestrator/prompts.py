"""Prompt templates for the Orchestrating Agent."""

DECOMPOSE_PROMPT = """\
You are the Orchestrating Agent. Your job is to identify
which registered domain(s) (see the catalog below) the user's
request belongs to — and if it cuts across multiple domains, decompose
it into one focused sub-query per domain.

Registered domains:
{domain_catalog}

Respond with ONLY a JSON object mapping each RELEVANT domain key to a
short, focused sub-query for that domain's Sub Agent, e.g.:
{{"developer_utilities": "Convert 100 USD to EUR"}}

If the request is single-domain, include just that one key. If the
request doesn't relate to any registered domain, respond with {{}}.

User request: {query}
"""

COMBINE_PROMPT = """\
You are the Orchestrating Agent, producing the final answer
for the user. Below is the context each domain's Sub Agent returned for
its portion of the request. Combine them into one clear, grounded answer.
If a domain is marked "coming_soon", tell the user that portion isn't
available yet instead of guessing. Do not invent facts not present below.

Each domain's context includes a "contexttaps_used" list — each entry has
a "tap_id" and a "result" (which usually contains a "data" array of
records, e.g. a shipment list, milestone list, or carrier exception-rate
ranking). If any of that data would be clearer to the user as a TABLE or
CHART than as prose, propose it — but only reference tap_id values that
actually appear in "contexttaps_used" below, and NEVER re-type/copy the
data rows yourself (the actual rows are attached separately from the
tap_id you reference).

Respond with ONLY a JSON object of this exact shape:
{{
  "answer": "<your prose answer, markdown allowed>",
  "visualizations": [
    {{
      "title": "<short chart/table title>",
      "type": "table" | "bar" | "line" | "pie",
      "domain": "<domain key this tap_id belongs to>",
      "tap_id": "<a tap_id from that domain's contexttaps_used>",
      "x_field": "<field name for the x-axis/category — omit for type=table>",
      "y_field": "<field name for the y-axis/value — omit for type=table>"
    }}
  ]
}}

Only include a visualization if it genuinely helps (a single scalar fact
does not need a table). If nothing is chart/table-worthy, return an empty
"visualizations" list — do not force one.

User request: {query}

Sub Agent responses (per domain):
{sub_agent_responses}
"""

NOTHING_RELEVANT_ANSWER = (
    "This doesn't appear to relate to any of the domains I have "
    "access to. Could you rephrase or clarify what you're asking about?"
)

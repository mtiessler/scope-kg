"""Text and targets of the user guide.

One source for the numbered screenshots (capture_guide.py), the documentation
page (build_docs.py) and the user guide in the thesis, so numbers and legends
cannot drift apart. Each mark is (locator, title, explanation); the locator is
evaluated against a Playwright page.
"""

SCREENS = [
    {
        "id": "ask",
        "title": "Ask a question",
        "caption": "The query form and the start page.",
        "intro": "SCOPE answers three fixed kinds of question. Pick one, give it a topic or a unit and run it. No query language is needed.",
        "setup": [],
        "height": 960,
        "marks": [
            (lambda p: p.get_by_role("radio", name="Expert finding").locator("xpath=ancestor::*[self::fieldset or @role='radiogroup' or count(.//input[@type='radio'])=3][1]"),
             "Question type", "Expert finding ranks people on a topic. Latent collaboration finds pairs of experts who have never published together. Technology transfer finds publications that came before a patent by the same person."),
            (lambda p: p.locator("#topic").locator("xpath=.."), "Topic", "One research topic, such as machine learning. SCOPE compares it with the keywords attached to publications and projects. Technology transfer needs no topic."),
            (lambda p: p.get_by_role("combobox").locator("xpath=.."), "Organisational unit", "Optional. Limits the answers to one faculty, institute or research unit and its direct sub-units. Leave it empty to search the whole university."),
            (lambda p: p.get_by_text("Minimum documents").locator("xpath=ancestor::*[self::summary or self::button or self::label or self::details][1]"),
             "Minimum documents", "How many matching documents a person needs to count as an expert. The default is 2. If nobody reaches it, SCOPE lowers it to 1 and says so."),
            (lambda p: p.get_by_role("button", name="Find experts", exact=True), "Run", "Starts the search. The label changes with the question type."),
            (lambda p: p.get_by_role("heading", name="Example questions").locator("xpath=following::*[self::ul or self::ol or self::div][1]"),
             "Example questions", "Ready-made questions. One click fills in the form and runs it."),
            (lambda p: p.get_by_role("heading", name="How SCOPE reports confidence").locator("xpath=following::*[self::ul or self::dl or self::ol][1]"),
             "Confidence key", "The three states an answer list can have: confirmed by graph keywords, weak or partial, and no reliable match."),
        ],
    },
    {
        "id": "results",
        "title": "Read the results",
        "caption": "Ranked answers for the topic machine learning.",
        "intro": "The page first says how well the topic was found, then lists the answers. The panel on the right explains the selected answer. The name in rows 5 and 6 is one person whose two records the funnel did not merge, a known limit.",
        "setup": ["expert_finding", "machine learning", ""],
        "height": 940,
        "marks": [
            (lambda p: p.get_by_role("heading", name="Experts in machine learning").locator("xpath=.."), "What was asked", "The question, the number of answers and the unit they cover. Lists are cut off at ten."),
            (lambda p: p.locator("#retrieval-heading"), "Match report", "How the topic was found. Here a graph keyword equals the topic. A yellow panel means a partial or weak match."),
            (lambda p: p.locator("section[aria-labelledby=retrieval-heading]").get_by_text("Evidence strength").last.locator("xpath=ancestor-or-self::*[contains(., 'Strong')][1]"), "Evidence strength", "Strong, moderate, weak or none. A fixed rule sets it from the match and the document minimum. It is not a probability that the answer is right."),
            (lambda p: p.locator("section[aria-labelledby=retrieval-heading] ul li").first, "Matched keywords", "The graph keywords that were used, each with its number of documents."),
            (lambda p: p.get_by_text("Tie-breaks").locator("xpath=.."), "Ranking rule", "What the order is based on. Tie-breaks shows what decides between equal counts. A higher rank means more matching documents, not better research."),
            (lambda p: p.get_by_text("Copy link").locator("xpath=ancestor::div[1]"), "Share, export, shortlist", "Copies a link to this result, saves the evidence as Markdown or JSON, or shows only the answers you bookmarked."),
            (lambda p: p.locator("button[data-row]").first.locator("xpath=.."), "Answer", "Rank, name, number of matching documents and the years they span. The bookmark adds the answer to the shortlist. The arrow keys move through the list."),
            (lambda p: p.get_by_role("complementary", name="Evidence for the selected answer").get_by_role("heading").first.locator("xpath=.."), "Claim", "The selected answer in one sentence, so that it can be checked against the documents below."),
            (lambda p: p.get_by_role("heading", name="Matching documents").locator("xpath=.."), "Matching documents", "The publications and projects behind the answer. The icons open the DOI and copy the reference."),
            (lambda p: p.get_by_text("How this was derived").locator("xpath=ancestor-or-self::summary[1]"), "Derivation", "Opens the audit trail with the conditions checked, the rule and the base facts."),
        ],
    },
    {
        "id": "evidence",
        "title": "Check why two people were paired",
        "caption": "Evidence and audit trail of a latent-collaboration answer.",
        "intro": "A latent-collaboration answer makes two claims: both people work on the topic, and they have no joint publication in the graph. Each claim has its own evidence.",
        "setup": ["latent_collab", "machine learning", "Faculty of Informatics"],
        "expand": True,
        "split": "How this was derived",
        "marks": [
            (lambda p: p.get_by_role("complementary", name="Evidence for the selected answer").get_by_role("heading").first.locator("xpath=.."), "Claim", "The pair and what is claimed about it."),
            (lambda p: p.get_by_text("No co-authored publication anywhere in the graph").first, "Negative check", "No joint publication was found anywhere in the graph. The two may still have published together outside the available data, or under a duplicate record of the same person."),
            (lambda p: p.get_by_role("complementary", name="Evidence for the selected answer").get_by_role("heading", name="Documents by").first.locator("xpath=.."), "Documents per person", "The matching documents of each person, listed separately."),
            (lambda p: p.get_by_role("heading", name="Negative conditions").locator("xpath=../.."), "Conditions checked", "The exclusion that was tested, in words and as a formal expression."),
            (lambda p: p.get_by_role("heading", name="Applied rule").locator("xpath=../.."), "Applied rule", "The rule that describes the query. It is a fixed description of the query pattern, not a trace of a rule engine."),
            (lambda p: p.get_by_role("heading", name="Base facts").locator("xpath=.."), "Base facts", "The records read from the graph, with their source and the keyword that matched. This is the part to verify."),
        ],
    },
    {
        "id": "patents",
        "title": "Follow a publication to a patent",
        "caption": "A technology-transfer answer with its evidence chain.",
        "intro": "This question links a publication to a later patent through a person who is both author and inventor.",
        "setup": ["tech_transfer", "", ""],
        "height": 850,
        "marks": [
            (lambda p: p.get_by_role("combobox").locator("xpath=.."), "Unit", "The list offers only units that have at least one such link, with the number of results."),
            (lambda p: p.locator("section[aria-labelledby=retrieval-heading]"), "What the link means", "The strength is never above moderate here, because the graph records no citation between the publication and the patent."),
            (lambda p: p.locator("button[data-row]").first.locator("xpath=.."), "Answer", "Publication, patent, the connecting person and both years. The same patent can appear several times with different publications."),
            (lambda p: p.get_by_role("heading", name="Evidence chain").locator("xpath=.."), "Evidence chain", "The three steps from publication through person to patent. The order in time and the shared person are facts from the graph. An actual transfer of knowledge is not shown."),
        ],
    },
    {
        "id": "nomatch",
        "title": "When nothing reliable is found",
        "caption": "No graph keyword matches the topic.",
        "intro": "If no graph keyword matches the topic, SCOPE says so before it shows any name.",
        "setup": ["expert_finding", "reproducible polymers", ""],
        "height": 780, "crop": 590,
        "marks": [
            (lambda p: p.locator("#no-match-heading"), "No reliable match", "Full-text search found names, but no keyword confirms them. In the evaluation such answers were rarely relevant."),
            (lambda p: p.get_by_text("Try an existing graph keyword instead").locator("xpath=.."), "Suggested keywords", "Keywords that exist in the graph and resemble the topic. One click searches again."),
            (lambda p: p.get_by_role("button", name="unverified"), "Show anyway", "Displays the unverified names with a warning. Treat them as leads to check by hand."),
            (lambda p: p.get_by_text("How this query was processed").locator("xpath=ancestor-or-self::summary[1]"), "Processing details", "Which search paths were tried, the matched keywords and the size of the subgraph."),
        ],
    },
]

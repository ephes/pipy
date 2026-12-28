"""The DE34a ranking cases (``tests/fixtures/durable/tool-search-rank-v1.expected.json``).

Prints the case list as JSON; ``search_capture.mts`` runs Pi durable
1.12.0's ``ranking.ts`` over it and adds the expected values:

    python -I scripts/durable_reference/search_cases.py > cases.json
    node scripts/durable_reference/search_capture.mts <pi checkout> cases.json

The first cases are Pi ``search.test.ts``'s, then rules those do not reach
(stop words, plurals, identifiers, exact names, limits, namespaces, ties),
then seeded random document sets.
"""

import json
import random
import sys


def doc(name, text, namespace_text=None):
    found = {"name": name, "text": text}
    if namespace_text is not None:
        found["namespaceText"] = namespace_text
    return found


tokenize = [
    # Pi search.test.ts "tokenize"
    "listIssues for the GitHub_repo",
    "searches queries HTTPServer",
    "repo.issues/search:queries",
    "搜索仓库问题",
    "文書を検索",
    "문서 검색",
    "ค้นหาเอกสาร",
    "Поиск документов",
    "البحث عن الملفات",
    "फ़ाइल खोजें",
    "Éléments cafés",
    "搜索GitHub_repoIssues résumé cafés",
    "CAFÉ café",
    " \t，。!? 😀 ",
    # Rules the Pi cases do not reach
    "",
    "the a an of",
    "boxes wishes classes buzzes fizzes",
    "bus gas glass ss s is",
    "parties ties flies",
    "XMLHttpRequest getHTTPResponseCode iOS10Device",
    "v2Api api2V route66",
    "naïve Ünïcödé ﬁle",
    "Straße STRASSE",
    "ΣΊΣΥΦΟΣ όσος",
    "İstanbul",
    "mcp__dev-app__thread_read",
    "tab\tnew\nline\r\nreturn",
    "123 4.5 6,7",
    "emoji😀inside",
    "𝐀𝐁𝐂 bold",
    "ﾃｽﾄ カタカナ ひらがな",
    "東京タワーへ行く",
    "日本語のテキスト",
    "한국어문서검색",
    "ສະບາຍດີ",
    "ខ្មែរ",
    "မြန်မာ",
    "中",
    "abc中文def",
    "Ⅻ ½ ²",
]

base = [
    doc(
        "mcp__github__list_issues", "List issues in a repository. state open or closed"
    ),
    doc("mcp__github__create_pull_request", "Open a pull request."),
    doc("mcp__linear__search_issues", "Search Linear issues by text."),
    doc("mcp__docs__search", "Search the documentation."),
]
named = [
    doc("mcp__app__queue_read", "Read a queued message of this thread."),
    doc(
        "mcp__dev-app__thread_read",
        "Read durable state and a paginated timeline from any thread. The default "
        "view returns user messages, assistant messages and plans. Continue with "
        "afterPosition until hasMore is false.",
    ),
]
ci = [
    doc("mcp__ci__status", "Deploy status: last deploy, deploy log, deploy errors."),
    doc(
        "mcp__ci__deploy_release",
        "Start a release of the current branch to an environment, run the "
        "migrations, switch traffic over, and wait until the new version is live "
        "and healthy.",
    ),
]
peekaboo_ns = "mcp__peekaboo Peekaboo controls macOS apps by app name."
whole = [
    doc(
        "mcp__peekaboo__see",
        "Capture the app window of the peekaboo app and describe the app.",
        peekaboo_ns,
    ),
    doc("mcp__peekaboo__menu", "Click a menu item of an app.", peekaboo_ns),
    doc(
        "mcp__peekaboo__app",
        "Launch, quit, relaunch, focus, hide, or switch applications. Targets an "
        "application by name, bundle identifier, or process ID, and can wait until "
        "it is ready.",
        peekaboo_ns,
    ),
    doc("mcp__app__queue_read", "Read a queued message of this thread."),
    doc(
        "mcp__dev-app__thread_read",
        "Read durable state and a paginated timeline from any thread. The default "
        "view returns user messages, assistant messages and plans.",
    ),
]
coverage = [
    doc(
        "mcp__peekaboo__app",
        "Launch, quit, focus, or switch applications by name or bundle identifier.",
    ),
    doc(
        "mcp__peekaboo__see",
        "Capture the app window and describe the UI elements of the app.",
    ),
    doc("mcp__peekaboo__window", "Move, resize, or close a window of an app."),
    doc(
        "mcp__peekaboo__image", "Take a screenshot of the screen, an app, or a window."
    ),
]
localized = [
    ("搜索仓库问题", "问题"),
    ("文書を検索", "検索"),
    ("문서 검색", "검색"),
    ("ค้นหาเอกสาร", "เอกสาร"),
    ("Поиск документов", "документов"),
    ("البحث عن الملفات", "الملفات"),
    ("फ़ाइल खोजें", "खोजें"),
    ("Rechercher un café", "café"),
]

rank = [
    # Pi search.test.ts "rankDocuments"
    ("issue", base, 8),
    ("pull requests", base, 8),
    ("search", base, 1),
    ("search", base, 8),
    ("closed", base, 8),
    *((query, [*base, doc("localized", text)], 8) for text, query in localized),
    ("kubernetes", base, 8),
    ("the", base, 8),
    ("未知", base, 8),
    (
        "kubernetes",
        [doc("mcp__x__run", "Run it.", "mcp__x Kubernetes cluster tools")],
        8,
    ),
    *(
        (query, named, 1)
        for query in (
            "thread_read",
            "dev_app__thread_read",
            "mcp__dev-app__thread_read",
            "Thread_Read",
            "read",
        )
    ),
    ("deploy", ci, 1),
    ("peekaboo app", whole, 1),
    ("open the peekaboo app tool", whole, 1),
    ("read thread_read state", whole, 1),
    ("describe window", whole, 1),
    ("screenshot window", coverage, 1),
    ("describe app", coverage, 1),
    ("window", coverage, 1),
    # Whole orders, limits, edge cases
    ("peekaboo app", whole, 8),
    ("open the peekaboo app tool", whole, 8),
    ("screenshot window", coverage, 8),
    ("app window", coverage, 8),
    ("issue", base, 0),
    ("issue", base, -1),
    ("issue", [], 8),
    ("", base, 8),
    ("   ", base, 8),
    ("issues issue ISSUES", base, 8),
    ("mcp", base, 8),
    ("github", base, 8),
    ("MCP__GITHUB__LIST_ISSUES", base, 8),
    ("list-issues", base, 8),
    ("github__list_issues", base, 8),
    ("__list_issues", base, 8),
    ("list issues github", base, 8),
    ("tool", [doc("a", "tool"), doc("b", "tool"), doc("c", "tool")], 8),
    ("tool", [doc("a", ""), doc("b", ""), doc("tool", "")], 8),
    ("x", [doc("x", "x x x x"), doc("y", "x")], 8),
    ("café", [doc("mcp__café__menu", "Order something."), doc("menu", "café")], 8),
    ("menu", [doc("mcp__café__menu", "Order something."), doc("menu", "café")], 8),
    ("caf___menu", [doc("mcp__café__menu", "Order something.")], 8),
    ("😀", [doc("mcp__😀__x", "Emoji tool.")], 8),
    ("__x", [doc("mcp__😀__x", "Emoji tool.")], 8),
    ("$dollar", [doc("$dollar", "money"), doc("dollar", "money")], 8),
    (
        "cluster",
        [
            doc("mcp__k8s__pods", "List pods.", "k8s Kubernetes cluster tools"),
            doc("mcp__k8s__nodes", "List nodes.", "k8s Kubernetes cluster tools"),
            doc("cluster_status", "Status."),
        ],
        8,
    ),
    (
        "cluster",
        [
            doc("mcp__k8s__pods", "List pods.", "k8s " + "Kubernetes cluster " * 40),
            doc("status", "cluster"),
        ],
        8,
    ),
]

# Seeded random document sets over a small vocabulary, so terms collide.
rng = random.Random(3434)
words = [
    "issue",
    "issues",
    "repo",
    "repository",
    "pull",
    "request",
    "search",
    "list",
    "read",
    "thread",
    "deploy",
    "release",
    "status",
    "window",
    "app",
    "screen",
    "file",
    "files",
    "query",
    "queries",
    "the",
    "of",
    "Kubernetes",
    "cluster",
    "getItem",
    "HTTPServer",
    "café",
    "Поиск",
]
servers = ["github", "linear", "dev-app", "ci", "k8s"]
for _ in range(60):
    documents = []
    used = set()
    for _ in range(rng.randint(1, 9)):
        server = rng.choice(servers)
        local = "_".join(rng.sample(words[:20], rng.randint(1, 3))).lower()
        name = rng.choice([f"mcp__{server}__{local}", local, f"{server}_{local}"])
        if name in used:
            continue
        used.add(name)
        text = " ".join(rng.choice(words) for _ in range(rng.randint(0, 25)))
        namespace = (
            f"mcp__{server} {server} {' '.join(rng.sample(words, 3))}"
            if rng.random() < 0.4
            else None
        )
        documents.append(doc(name, text, namespace))
    query = " ".join(rng.choice(words) for _ in range(rng.randint(1, 4)))
    if rng.random() < 0.15:
        query = rng.choice(documents)["name"].split("__")[-1]
    rank.append((query, documents, rng.choice([1, 3, 8, 100])))

json.dump(
    {
        "tokenize": tokenize,
        "rank": [
            {"query": query, "documents": documents, "limit": limit}
            for query, documents, limit in rank
        ],
    },
    sys.stdout,
    ensure_ascii=False,
    indent=1,
)

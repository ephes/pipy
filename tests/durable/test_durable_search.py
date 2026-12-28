"""DE34a: Pi durable 1.12.0's tool search ranking and tokenizer.

The expected values are captures of Pi durable's own ``ranking.ts`` (pin
``145f6b3a``; ``scripts/durable_reference/search_capture.mts`` over
``search_cases.py``): Pi ``ranking.test.ts``'s cases, rules those do not
reach, and seeded random document sets. ``rank_documents`` must give every
captured ranking exactly. ``tokenize`` must give every captured term list
except for text in scripts written without spaces, which Pi segments with
ICU's dictionaries: there the native terms are pinned here (DE34 decision
3) and the rankings still agree.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipy_harness.native.durable.search import (
    SearchDocument,
    rank_documents,
    tokenize,
)

FIXTURE = (
    Path(__file__).parents[1] / "fixtures/durable/tool-search-rank-v1.expected.json"
)
CAPTURE = json.loads(FIXTURE.read_text())

# DE34 decision 3: overlapping bigrams where Pi uses ICU's dictionaries.
NATIVE_TERMS = {
    "搜索仓库问题": ["搜索", "索仓", "仓库", "库问", "问题"],
    "文書を検索": ["文書", "書を", "を検", "検索"],
    "ค้นหาเอกสาร": ["ค้น", "นห", "หา", "าเ", "เอ", "อก", "กส", "สา", "าร"],
    "ﾃｽﾄ カタカナ ひらがな": ["ﾃｽﾄ", "カタカナ", "ひら", "らが", "がな"],
    "東京タワーへ行く": ["東京", "タワー", "へ行", "行く"],
    "日本語のテキスト": ["日本", "本語", "語の", "テキスト"],
    "ສະບາຍດີ": ["ສະ", "ະບ", "ບາ", "າຍ", "ຍດີ"],
    "ខ្មែរ": ["ខ្មែ", "មែរ"],
    "မြန်မာ": ["မြန်", "န်မာ"],
}


# Captured rankings whose native order differs from Pi's (DE34 decision 3):
# case index -> native names. None so far; every captured order is Pi's.
DECLARED_RANKINGS: dict[int, list[str]] = {}


def doc(name, text, namespace_text=None):
    return SearchDocument(name, text, namespace_text)


def documents_of(case):
    return [
        doc(d["name"], d["text"], d.get("namespaceText")) for d in case["documents"]
    ]


def test_the_capture_is_pi_durable_1_12_0s_search_over_every_case():
    reference = CAPTURE["reference"]
    assert reference["commit"] == "145f6b3a1f9239e82e587ad60a17290227ae1b55"
    assert reference["sources"] == ["packages/codemode/src/ranking.ts"]
    assert len(CAPTURE["tokenize"]) == 40
    assert len(CAPTURE["rank"]) == 118
    # Every declared difference is a captured case.
    assert set(NATIVE_TERMS) <= {case["text"] for case in CAPTURE["tokenize"]}


@pytest.mark.parametrize(
    "case", CAPTURE["tokenize"], ids=lambda case: repr(case["text"])[:40]
)
def test_tokenize_gives_pis_terms_outside_unspaced_scripts(case):
    expected = NATIVE_TERMS.get(case["text"], case["terms"])
    assert tokenize(case["text"]) == expected


@pytest.mark.parametrize("index", range(len(CAPTURE["rank"])))
def test_rank_documents_gives_pis_ranking(index):
    case = CAPTURE["rank"][index]
    expected = DECLARED_RANKINGS.get(index, case["names"])
    assert rank_documents(case["query"], documents_of(case), case["limit"]) == expected


def test_the_random_sets_use_only_spaced_scripts():
    # Decision 3: these must rank as Pi does, so no bigram text in them.
    unspaced = set("".join(NATIVE_TERMS).replace(" ", ""))
    for case in CAPTURE["rank"][-60:]:
        texts = [case["query"]] + [
            d["name"] + d["text"] + d.get("namespaceText", "")
            for d in case["documents"]
        ]
        assert not unspaced & set("".join(texts))
        assert all(ord(c) < 0x0E00 for c in "".join(texts))


# Pi ranking.test.ts, literally.


def test_splits_camel_case_and_snake_case_drops_stop_words_and_folds_plurals():
    assert tokenize("listIssues for the GitHub_repo") == [
        "list",
        "issue",
        "git",
        "hub",
        "repo",
    ]
    assert tokenize("searches queries HTTPServer") == [
        "search",
        "query",
        "http",
        "server",
    ]
    assert tokenize("repo.issues/search:queries") == [
        "repo",
        "issue",
        "search",
        "query",
    ]


def test_preserves_non_ascii_words_and_splits_mixed_language_identifiers():
    assert tokenize("搜索GitHub_repoIssues résumé cafés") == [
        "搜索",
        "git",
        "hub",
        "repo",
        "issue",
        "résumé",
        "cafés",
    ]


def test_normalizes_canonically_equivalent_unicode_text():
    assert tokenize("CAFÉ café") == ["café", "café"]


def test_ignores_whitespace_punctuation_and_emoji():
    assert tokenize(" \t，。!? 😀 ") == []


BASE = [
    doc(
        "mcp__github__list_issues", "List issues in a repository. state open or closed"
    ),
    doc("mcp__github__create_pull_request", "Open a pull request."),
    doc("mcp__linear__search_issues", "Search Linear issues by text."),
    doc("mcp__docs__search", "Search the documentation."),
]


def test_ranks_by_term_relevance_and_respects_the_limit():
    assert rank_documents("issue", BASE, 8) == [
        "mcp__linear__search_issues",
        "mcp__github__list_issues",
    ]
    assert rank_documents("pull requests", BASE, 8)[0] == (
        "mcp__github__create_pull_request"
    )
    assert len(rank_documents("search", BASE, 1)) == 1
    assert rank_documents("closed", BASE, 8) == ["mcp__github__list_issues"]


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("搜索仓库问题", "问题"),
        ("文書を検索", "検索"),
        ("문서 검색", "검색"),
        ("ค้นหาเอกสาร", "เอกสาร"),
        ("Поиск документов", "документов"),
        ("البحث عن الملفات", "الملفات"),
        ("फ़ाइल खोजें", "खोजें"),
        ("Rechercher un café", "café"),
    ],
)
def test_matches_unicode_queries(text, query):
    assert rank_documents(query, [*BASE, doc("localized", text)], 8) == ["localized"]


def test_returns_nothing_for_unknown_or_empty_queries():
    assert rank_documents("kubernetes", BASE, 8) == []
    assert rank_documents("the", BASE, 8) == []
    assert rank_documents("未知", BASE, 8) == []


def test_searches_the_namespace_text():
    namespaced = [doc("mcp__x__run", "Run it.", "mcp__x Kubernetes cluster tools")]
    assert rank_documents("kubernetes", namespaced, 8) == ["mcp__x__run"]


def test_ranks_a_tool_first_when_the_query_is_its_name():
    named = [
        doc("mcp__app__queue_read", "Read a queued message of this thread."),
        doc(
            "mcp__dev-app__thread_read",
            "Read durable state and a paginated timeline from any thread. The "
            "default view returns user messages, assistant messages and plans. "
            "Continue with afterPosition until hasMore is false.",
        ),
    ]
    for query in (
        "thread_read",
        "dev_app__thread_read",
        "mcp__dev-app__thread_read",
        "Thread_Read",
    ):
        assert rank_documents(query, named, 1) == ["mcp__dev-app__thread_read"]
    # Partial names still rank by BM25.
    assert rank_documents("read", named, 1) == ["mcp__app__queue_read"]


def test_ranks_a_name_match_above_mentions_in_descriptions():
    ci = [
        doc(
            "mcp__ci__status", "Deploy status: last deploy, deploy log, deploy errors."
        ),
        doc(
            "mcp__ci__deploy_release",
            "Start a release of the current branch to an environment, run the "
            "migrations, switch traffic over, and wait until the new version is "
            "live and healthy.",
        ),
    ]
    assert rank_documents("deploy", ci, 1) == ["mcp__ci__deploy_release"]


def test_ranks_a_tool_first_when_the_query_contains_its_whole_name():
    peekaboo = "mcp__peekaboo Peekaboo controls macOS apps by app name."
    named = [
        doc(
            "mcp__peekaboo__see",
            "Capture the app window of the peekaboo app and describe the app.",
            peekaboo,
        ),
        doc("mcp__peekaboo__menu", "Click a menu item of an app.", peekaboo),
        doc(
            "mcp__peekaboo__app",
            "Launch, quit, relaunch, focus, hide, or switch applications. Targets "
            "an application by name, bundle identifier, or process ID, and can "
            "wait until it is ready.",
            peekaboo,
        ),
        doc("mcp__app__queue_read", "Read a queued message of this thread."),
        doc(
            "mcp__dev-app__thread_read",
            "Read durable state and a paginated timeline from any thread. The "
            "default view returns user messages, assistant messages and plans.",
        ),
    ]
    assert rank_documents("peekaboo app", named, 1) == ["mcp__peekaboo__app"]
    assert rank_documents("open the peekaboo app tool", named, 1) == [
        "mcp__peekaboo__app"
    ]
    assert rank_documents("read thread_read state", named, 1) == [
        "mcp__dev-app__thread_read"
    ]
    # Without the whole name, mentions in descriptions decide.
    assert rank_documents("describe window", named, 1) == ["mcp__peekaboo__see"]


def test_ranks_a_tool_matching_more_query_terms_first_whatever_the_scores():
    peekaboo = [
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
            "mcp__peekaboo__image",
            "Take a screenshot of the screen, an app, or a window.",
        ),
    ]
    # `window` and `app` are whole names, but each covers one of the two terms.
    assert rank_documents("screenshot window", peekaboo, 1) == ["mcp__peekaboo__image"]
    assert rank_documents("describe app", peekaboo, 1) == ["mcp__peekaboo__see"]
    # An exact name still ranks first.
    assert rank_documents("window", peekaboo, 1) == ["mcp__peekaboo__window"]


# Native rules the capture cannot show.


def test_a_mark_without_a_base_and_other_numbers_are_not_words():
    assert tokenize("́x ½ ² ① ⅫX") == ["x", "ⅻx"]


def test_a_one_character_term_inside_an_unspaced_run_finds_nothing():
    # The known limit of decision 3: Pi's dictionary splits を out of 文書を検索.
    assert rank_documents("を", [doc("t", "文書を検索")], 8) == []
    assert rank_documents("を", [doc("t", "文書 を 検索")], 8) == ["t"]


@pytest.mark.parametrize(
    ("query", "text"),
    [
        ("ファイル", "ファイルを開く"),
        ("テキスト", "日本語のテキスト"),
        ("タワー", "東京タワーへ行く"),
        ("ファイル", "設定ファイル"),
    ],
)
def test_a_katakana_word_next_to_han_or_hiragana_is_found(query, text):
    assert rank_documents(query, [doc("t", text), doc("u", "other")], 8) == ["t"]


@pytest.mark.parametrize(
    ("text", "terms"),
    [
        ("すごーい", ["すご", "ごー", "ーい"]),
        ("漢ー字", ["漢ー", "ー字"]),
        ("すごｰい", ["すご", "ごｰ", "ｰい"]),
        ("こヽろ", ["こヽ", "ヽろ"]),
        ("いすヾ", ["いす", "すヾ"]),
        ("すごーーい", ["すご", "ごー", "ーー", "ーい"]),
        # After Katakana or on its own the mark stays Katakana, as before.
        ("カーテン", ["カーテン"]),
        ("ー", ["ー"]),
        ("abcー", ["abc", "ー"]),
        # After Thai or Khmer it is not part of that run.
        ("ไทยー", ["ไท", "ทย", "ー"]),
        ("ខ្មែរー", ["ខ្មែ", "មែរ", "ー"]),
    ],
)
def test_a_prolonged_sound_or_iteration_mark_stays_in_a_hiragana_or_han_run(
    text, terms
):
    """``ー``, ``ｰ``, ``ヽ`` and ``ヾ`` after Hiragana or Han continue that
    run (DE34a review): ``すごーい`` yields no lone ``ー`` term."""
    assert tokenize(text) == terms
    assert rank_documents("ー", [doc("t", "すごーい")], 8) == []


def test_the_ranker_reads_but_never_changes_its_documents():
    documents = (doc("a", "alpha"), doc("b", "beta alpha", "ns"))
    before = list(documents)
    assert rank_documents("alpha", documents, 8) == ["a", "b"]
    assert list(documents) == before

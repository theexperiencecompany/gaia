"""Each kind helper declares its kind, owner and column comment exactly once."""

from app.db.tables.column_kinds import (
    CLI_OWNED,
    DECLARED,
    LEAVING,
    RECORDED,
    Author,
    ColumnKind,
    DeclaredKind,
    IdIssuer,
    Process,
    Reader,
    cli_owned,
    external_id,
    free_label,
    leaving,
    own_handle,
    process_id,
    provider_vocabulary,
    recorded_fact,
)


def test_external_id_names_the_issuer() -> None:
    assert external_id(IdIssuer.DODO) == {
        "info": {DECLARED: DeclaredKind(ColumnKind.EXTERNAL_ID, IdIssuer.DODO)},
        "comment": "An id the Dodo issues; not a row of ours",
    }


def test_own_handle_has_no_owner() -> None:
    assert own_handle() == {
        "info": {DECLARED: DeclaredKind(ColumnKind.OWN_HANDLE, None)},
        "comment": "This row's own handle; it references nothing",
    }


def test_process_id_names_the_process() -> None:
    assert process_id(Process.ARQ_JOB) == {
        "info": {DECLARED: DeclaredKind(ColumnKind.PROCESS_ID, Process.ARQ_JOB)},
        "comment": "The id of an ARQ job; those are not rows",
    }


def test_provider_vocabulary_names_the_issuer() -> None:
    assert provider_vocabulary(IdIssuer.COMPOSIO) == {
        "info": {DECLARED: DeclaredKind(ColumnKind.PROVIDER_VOCABULARY, IdIssuer.COMPOSIO)},
        "comment": "Values the Composio defines; the set is theirs",
    }


def test_free_label_names_the_author() -> None:
    assert free_label(Author.MODEL) == {
        "info": {DECLARED: DeclaredKind(ColumnKind.FREE_LABEL, Author.MODEL)},
        "comment": "A label the model writes; no fixed set",
    }


def test_recorded_fact_names_the_reader() -> None:
    assert recorded_fact(Reader.OPERATOR_QUERIES) == {
        "info": {RECORDED: Reader.OPERATOR_QUERIES},
        "comment": "Recorded for analysis by operator queries; the app writes it, SQL reads it",
    }


def test_cli_owned_marks_the_column_and_keeps_its_meaning() -> None:
    assert cli_owned("The installed version") == {
        "info": {CLI_OWNED: True},
        "comment": "The installed version; read and written by the self-host CLI (packages/cli/src/upgrades/record.ts)",
    }


def test_a_leaving_column_is_marked_and_the_database_is_not_changed_for_it() -> None:
    assert leaving() == {"info": {LEAVING: True}}


def test_the_info_keys_are_stable_strings() -> None:
    assert (DECLARED, RECORDED, CLI_OWNED, LEAVING) == (
        "declared_kind",
        "recorded_fact",
        "cli_owned",
        "leaving",
    )

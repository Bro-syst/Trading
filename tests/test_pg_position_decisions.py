import pytest

from platform_pg_positions import validate_decision_graph, validate_user_links

P = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
S = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
D = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
E = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd'


def decision(identifier=D, previous=None, outcome='confirm'):
    return {'decision_id': identifier, 'position_id': P, 'supersedes': previous,
            'subject': {'type': 'source_link', 'source_version_id': S, 'role': 'primary', 'outcome': outcome}}


def test_current_positive_decision_and_uuid_case():
    heads = validate_decision_graph(P.upper(), [decision(), decision(E, D)])
    validate_user_links([{'source_version_id': S.upper(), 'basis': 'user', 'decision_id': E.upper(), 'role': 'primary'}], [], heads)
    with pytest.raises(ValueError):
        validate_user_links([{'source_version_id': S, 'basis': 'user', 'decision_id': D, 'role': 'primary'}], [], heads)


def test_reject_cycles_and_duplicate_roots():
    with pytest.raises(ValueError):
        validate_decision_graph(P, [decision(D, E), decision(E, D)])
    with pytest.raises(ValueError):
        validate_decision_graph(P, [decision(D), decision(E)])
    heads = validate_decision_graph(P, [decision(outcome='reject')])
    with pytest.raises(ValueError):
        validate_user_links([{'source_version_id': S, 'basis': 'user', 'decision_id': D, 'role': 'primary'}], [], heads)

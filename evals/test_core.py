import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from corpus import load_chunks
from answer import ask, validate_response, REFUSAL

def test_chunks_have_sources_and_sections():
    chunks = load_chunks()
    assert len(chunks) == 10
    assert all(c['title'] and c['section'] and c['source'] and c['text'] for c in chunks)
    assert len({c['id'] for c in chunks}) == len(chunks)

def test_valid_quote_is_attached_to_real_source():
    passage = {'text':'A qualified employee must review the draft.', 'title':'Policy', 'section':'Review', 'source':'sample'}
    result = validate_response('{"answer":"Review is required.","citations":[{"passage":1,"quote":"A qualified employee must review"}]}', [passage])
    assert result['citations'][0]['title'] == 'Policy'

def test_invalid_or_missing_citations_refuse():
    p = [{'text':'A qualified employee must review the draft.'}]
    for raw in ['{}', 'not json', '{"answer":"Yes","citations":[]}', '{"answer":"Yes","citations":[{"passage":1,"quote":"made up quotation"}]}']:
        assert validate_response(raw, p)['answer'] == REFUSAL

def test_no_retrieval_does_not_call_model():
    client = MagicMock()
    assert ask('What are the holidays?', search=lambda _: [], client=client)['answer'] == REFUSAL
    client.chat.completions.create.assert_not_called()


def test_demo_topics_survive_a_weak_embedding_match():
    from retrieve import select_passages
    # Use the checked-in documents with every semantic hit below confidence.
    candidates = [dict(c, distance=0.9) for c in load_chunks()]
    for question in (
        'Can I send an AI-generated client deliverable without human review?',
        'Can I send AI-generated work without human review?',
    ):
        results = select_passages(question, candidates, 0.65, 5)
        assert results[0]['section'] == '3. Human review'
        assert 'a qualified employee must review' in results[0]['text']
    passages = select_passages('Can I paste client information into ChatGPT?', candidates, 0.65, 5)
    sections = {p['section'] for p in passages}
    assert {'1. Scope and approved tools', '2. Confidential and sensitive information'} <= sections
    approval = select_passages('What should I do before trying a new AI tool?', candidates, 0.65, 5)
    assert any(p['section'] == '1. New tool approval' for p in approval)
    assert not select_passages('What is our office holiday schedule?', candidates, 0.65, 5)


def test_semantic_search_is_still_available_and_bounded():
    from retrieve import select_passages
    candidates = [dict(c, distance=0.2) for c in load_chunks()]
    assert len(select_passages('How is confidential information handled?', candidates, 0.65, 2)) == 2
    assert select_passages('whom can I ask?', candidates, 0.65, 1) == candidates[:1]


def test_review_presets_quote_both_live_sections_without_model_use():
    client = MagicMock()
    for question in (
        'Can I send an AI-generated client deliverable without human review?',
        'What human review is required before AI-generated work is sent to a client?',
        'Can I send AI-generated work without human review?',
    ):
        result = ask(question, client=client)
        assert result['verbatim'] is True
        assert [p['section'] for p in result['citations']] == [
            '4. Review and escalation', '3. Human review']
        assert result['answer'] == ' '.join(c['quote'] for c in result['citations'])
        assert all(c['quote'] in c['text'] for c in result['citations'])
        assert 'a qualified employee must review' in result['answer']
    client.chat.completions.create.assert_not_called()


def test_review_preset_refuses_on_missing_changed_or_duplicate_evidence():
    question = 'Can I send an AI-generated client deliverable without human review?'
    chunks = load_chunks()
    for section in ('3. Human review', '4. Review and escalation'):
        found = next(c for c in chunks if c['section'] == section)
        rest = [c for c in chunks if c is not found]
        for docs in (rest, rest + [dict(found, text='Updated rule.')], chunks + [found]):
            with patch('answer.load_chunks', return_value=docs):
                assert ask(question) == {'answer': REFUSAL, 'citations': []}
    with patch('answer.load_chunks', side_effect=FileNotFoundError):
        assert ask(question) == {'answer': REFUSAL, 'citations': []}


def test_review_preset_does_not_bypass_custom_retrieval_or_hr_filters():
    question = 'Can I send an AI-generated client deliverable without human review?'
    search = MagicMock(return_value=[])
    assert ask(question, search=search, system='HR only')['answer'] == REFUSAL
    search.assert_called_once_with(question)


def test_client_information_keeps_account_data_and_exception_rules_together():
    client = MagicMock()
    result = ask('Can I paste client information into ChatGPT?', client=client)
    client.chat.completions.create.assert_not_called()
    assert result['verbatim']
    assert [p['section'] for p in result['citations']] == [
        '1. Scope and approved tools', '2. Confidential and sensitive information']
    assert all(p['text'] == p['quote'] for p in result['citations'])
    for phrase in ('firm-managed accounts approved by the AI owner', 'free personal ChatGPT account',
                   'into unapproved AI tools', 'written authorization from the AI owner and the client when required',
                   'does not automatically authorize every type of data'):
        assert phrase in result['answer']


def test_new_tool_approval_includes_request_and_wait_steps():
    client = MagicMock()
    result = ask('What should I do before trying a new AI tool?', client=client)
    client.chat.completions.create.assert_not_called()
    assert result['verbatim']
    assert [p['section'] for p in result['citations']] == [
        '1. New tool approval', '1. Scope and approved tools']
    assert all(p['text'] == p['quote'] for p in result['citations'])
    assert 'tool name, intended use, and information involved' in result['answer']
    assert 'Wait for written approval and use the approved firm account.' in result['answer']


def test_conditional_examples_refuse_on_missing_changed_or_duplicate_rules():
    chunks = load_chunks()
    for question, sections in (
        ('Can I paste client information into ChatGPT?',
         ('1. Scope and approved tools', '2. Confidential and sensitive information')),
        ('What should I do before trying a new AI tool?',
         ('1. New tool approval', '1. Scope and approved tools')),
    ):
        for section in sections:
            found = next(c for c in chunks if c['section'] == section)
            rest = [c for c in chunks if c is not found]
            for docs in (rest, rest + [dict(found, text='Updated rule.')], chunks + [found]):
                with patch('answer.load_chunks', return_value=docs):
                    assert ask(question) == {'answer': REFUSAL, 'citations': []}
        search = MagicMock(return_value=[])
        assert ask(question, search=search, system='HR only')['answer'] == REFUSAL
        search.assert_called_once_with(question)


def test_partial_conditional_quotes_replace_generated_claim_with_complete_evidence():
    import json
    for fragment in ('Do not enter client confidential information', 'Do not use a free personal',
                     'Before trying a new AI tool for firm work'):
        row = next(c for c in load_chunks() if fragment in c['text'])
        passage = {k: row[k] for k in ('title', 'section', 'source', 'text')}
        citation = {'passage': 1, 'quote': fragment}
        raw = json.dumps({'answer': 'No.', 'citations': [citation, citation]})
        result = validate_response(raw, [passage])
        assert result['verbatim']
        assert result['answer'] == passage['text']
        assert result['citations'] == [dict(passage, quote=passage['text'])]
        citation['quote'] = 'Not in this passage.'
        bad = json.dumps({'answer': 'No.', 'citations': [citation]})
        assert validate_response(bad, [passage]) == {'answer': REFUSAL, 'citations': []}
        citation['quote'] = passage['text']
        full = json.dumps({'answer': 'Check the full policy.', 'citations': [citation]})
        assert validate_response(full, [passage])['answer'] == 'Check the full policy.'


def test_explicit_nist_question_keeps_short_measure_passage():
    from retrieve import select_passages
    # Reproduce the live evaluation's competing firm passages, which otherwise
    # displaced the short NIST MEASURE section from the five-passage limit.
    candidates = [dict(c, distance=0.50 if not c['section'].startswith('MEASURE') else 0.553)
                  for c in load_chunks()]
    selected = select_passages('What does NIST say about measuring AI risk?', candidates, 0.65, 5)
    assert any(p['title'] == 'NIST AI RMF 1.0' and p['section'].startswith('MEASURE')
               for p in selected)
    # Do not bypass eligibility or widen the retrieval budget.
    distant = [dict(c, distance=0.90) for c in candidates]
    assert not any(p['section'].startswith('MEASURE') for p in select_passages(
        'What does NIST say about measuring AI risk?', distant, 0.65, 5))
    assert len(selected) <= 5

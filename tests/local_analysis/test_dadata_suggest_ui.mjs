import {test} from 'node:test';
import assert from 'node:assert/strict';
import {suggestSelection, suggestSearchGuard} from '../../local_analysis/static/editor.mjs';

test('partial name is retained while missing identifiers are supplied', () => {
  const result = suggestSelection({name:'Ромаш', inn:null, kpp:null, ogrn:null},
    {name:'ООО Ромашка', inn:'7707083893', kpp:null, ogrn:'1234567890123'});
  assert.deepEqual(result, {company:{inn:'7707083893', ogrn:'1234567890123'}, conflict:null, nameDiff:true});
});

test('a conflicting identifier prevents mixing all candidate fields', () => {
  for (const field of ['inn', 'kpp', 'ogrn']) {
    const result = suggestSelection({name:'Ромаш', [field]:'existing'}, {name:'ООО Ромашка', [field]:'different', inn:'new'});
    assert.equal(result.conflict, field);
    assert.equal(result.company, null);
  }
});

test('late search results cannot replace newer or edited query results', () => {
  const guard = suggestSearchGuard();
  const first = guard.start('Ромаш');
  const second = guard.start('Ромашка');
  assert.equal(first('Ромашка'), false);
  assert.equal(second('Ромашка'), true);
  guard.invalidate();
  assert.equal(second('Ромашка'), false);
  const third = guard.start('Ромашка');
  assert.equal(third('Ромашки'), false);
});

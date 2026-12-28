// node --test tests/ifclite_schema.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PINS, checkTable, checkWr11, inputs } from '../tools/ifclite_schema.mjs';

for (const pin of PINS) {
  test(`${pin.revision}: WR11 and field table agree; mutations are refused`, async () => {
    const { ast, registry, table } = await inputs(pin);
    assert.equal(checkWr11(ast, registry).length, 3);
    assert.ok(checkTable(ast, registry, table).entities > 700);

    const entity = (schema, name) => schema.entities.find((e) => e.name === name);
    const refuses = (mutate, message) => {
      const copy = { ast: structuredClone(ast), registry: structuredClone(registry) };
      mutate(copy);
      assert.throws(() => checkWr11(copy.ast, copy.registry), message);
    };
    refuses((c) => { entity(c.ast, 'IfcShapeModel').where.find((w) => w.label === 'WR11').expr.op = 'OR'; }, /WR11/);
    refuses((c) => { entity(c.ast, 'IfcShapeModel').inverse[0].forAttribute = 'Name'; }, /forward attribute/);
    refuses((c) => { entity(c.ast, 'IfcRepresentationMap').explicit.reverse(); }, /slot/);
    refuses((c) => { c.registry.entities.IfcShapeAspect.allAttributes.reverse(); }, /slot/);
    refuses((c) => { entity(c.ast, 'IfcTopologyRepresentation').abstract = true; }, /target subtypes/);

    const altered = (pattern, replacement, message) => {
      const text = table.replace(pattern, replacement);
      assert.notEqual(text, table);
      assert.throws(() => checkTable(ast, registry, text), message);
    };
    altered('b"IFCSHAPEASPECT", b"', 'b"IFCSHAPEASPECT", b"0', /arity/);
    altered(/(b"IFCSHAPEMODEL", b"\d+", )true/, '$1false', /abstract/);
    altered(/b"IFCSHAPEASPECT", b"0/, 'b"IFCSHAPEASPECT", b"1', /optional/);
    altered(/^.*b"IFCSHAPEASPECT".*\n/m, '', /entity set/);
  });
}

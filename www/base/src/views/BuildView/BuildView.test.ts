import {describe, expect, it} from 'vitest';
import {getResponsibleUsers} from './BuildView';

function makeProps(properties: Record<string, any>) {
  return {properties} as any;
}

describe('getResponsibleUsers', () => {
  it('includes owner property from force scheduler', () => {
    const props = makeProps({
      scheduler: ['force', 'Force Build Form'],
      owner: ['user@example.com', 'Force Build Form'],
    });

    expect(getResponsibleUsers(props, new Set())).toEqual({
      user: 'user@example.com',
    });
  });

  it('includes owners property list', () => {
    const props = makeProps({
      owners: [['him@example.com', 'her@example.com'], 'Build'],
    });

    expect(getResponsibleUsers(props, new Set())).toEqual({
      him: 'him@example.com',
      her: 'her@example.com',
    });
  });

  it('includes both owner and owners properties', () => {
    const props = makeProps({
      owner: ['First Last <first@example.com>', 'Force Build Form'],
      owners: [['second@example.com'], 'Build'],
    });

    expect(getResponsibleUsers(props, new Set())).toEqual({
      'First Last': 'first@example.com',
      second: 'second@example.com',
    });
  });

  it('keeps change authors', () => {
    const props = makeProps({});

    expect(getResponsibleUsers(props, new Set(['Author <author@example.com>']))).toEqual({
      Author: 'author@example.com',
    });
  });
});

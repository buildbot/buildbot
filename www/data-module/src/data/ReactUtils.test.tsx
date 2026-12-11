/*
  This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the
  MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

  Copyright Buildbot Team Members
*/

import {StrictMode} from 'react';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {act, cleanup, render} from '@testing-library/react';
import {observer} from 'mobx-react';
import axios from 'axios';
import MockAdapter from 'axios-mock-adapter';
import {DataClient} from './DataClient';
import {RestClient} from './RestClient';
import {WebSocketClient} from './WebSocketClient';
import {MockWebSocket} from './MockWebSocket';
import {MockDataClient} from './MockDataClient';
import {IDataAccessor} from './DataAccessor';
import {DataCollection} from './DataCollection';
import {DataMultiCollection} from './DataMultiCollection';
import {BaseClass} from './classes/BaseClass';
import {IDataDescriptor} from './classes/DataDescriptor';
import {RequestQuery} from './DataQuery';
import {
  DataClientContext,
  useDataAccessor,
  useDataApiDynamicQuery,
  useDataApiDynamicQueryResolved,
  useDataApiQuery,
  useDataApiSingleElementQuery,
  useDataApiSinglePropertiesQuery,
} from './ReactUtils';

class TestItem extends BaseClass {
  itemdata: string = '';
  itemid: number = 0;

  constructor(accessor: IDataAccessor, object: any) {
    super(accessor, 'items', String(object.itemid));
    this.update(object);
  }

  update(object: any) {
    this.itemid = object.itemid;
    this.itemdata = object.itemdata;
  }

  getSubItems(query: RequestQuery = {}) {
    return this.get<TestSubItem>('subitems', query, subItemDescriptor);
  }

  getProperties(query: RequestQuery = {}) {
    return this.getPropertiesImpl('properties', query);
  }

  static getAll(accessor: IDataAccessor, query: RequestQuery = {}) {
    return accessor.get<TestItem>('items', query, itemDescriptor);
  }
}

class ItemDescriptor implements IDataDescriptor<TestItem> {
  restArrayField = 'items';
  fieldId = 'itemid';

  parse(accessor: IDataAccessor, object: any) {
    return new TestItem(accessor, object);
  }
}

const itemDescriptor = new ItemDescriptor();

class TestSubItem extends BaseClass {
  subid: number = 0;
  subdata: string = '';

  constructor(accessor: IDataAccessor, object: any) {
    super(accessor, 'subitems', String(object.subid));
    this.update(object);
  }

  update(object: any) {
    this.subid = object.subid;
    this.subdata = object.subdata;
  }
}

class SubItemDescriptor implements IDataDescriptor<TestSubItem> {
  restArrayField = 'subitems';
  fieldId = 'subid';

  parse(accessor: IDataAccessor, object: any) {
    return new TestSubItem(accessor, object);
  }
}

const subItemDescriptor = new SubItemDescriptor();

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return {promise, resolve};
}

describe('ReactUtils', () => {
  const rootUrl = 'http://test.example.com/api/';
  let mock: MockAdapter;
  let restClient: RestClient;
  let webSocket: MockWebSocket;
  let webSocketClient: WebSocketClient;
  let client: DataClient;

  beforeEach(() => {
    vi.useFakeTimers({toFake: ['nextTick']});
    mock = new MockAdapter(axios);
    restClient = new RestClient(rootUrl);
    webSocket = new MockWebSocket();
    webSocket.readyState = webSocket.OPEN;
    webSocketClient = new WebSocketClient('url', (_) => webSocket);
    client = new DataClient(restClient, webSocketClient);
  });

  afterEach(() => {
    cleanup();
    mock.reset();
    vi.useRealTimers();
  });

  const flushPromisesAndTimers = async () => {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
      await vi.runAllTimersAsync();
    });
  };

  describe('useDataAccessor', () => {
    it('opens accessor after commit without render-time open/close and closes on dependency change and unmount', () => {
      const seenAccessors: IDataAccessor[] = [];
      let isRendering = false;
      let openDuringRender = 0;
      const origOpen = client.open.bind(client);
      const openSpy = vi.spyOn(client, 'open').mockImplementation(() => {
        if (isRendering) {
          openDuringRender += 1;
        }
        return origOpen();
      });

      const TestComponent = ({dep}: {dep: any[]}) => {
        isRendering = true;
        try {
          const accessor = useDataAccessor(dep);
          seenAccessors.push(accessor);
          return <div data-testid="open">{String(accessor.isOpen())}</div>;
        } finally {
          isRendering = false;
        }
      };

      const {rerender, unmount, getByTestId} = render(
        <DataClientContext.Provider value={client}>
          <TestComponent dep={[1]} />
        </DataClientContext.Provider>,
      );

      expect(openDuringRender).toBe(0);
      expect(openSpy).toHaveBeenCalledTimes(1);
      expect(getByTestId('open').textContent).toBe('true');
      const firstAccessor = seenAccessors[seenAccessors.length - 1];
      expect(seenAccessors.every((a) => a === firstAccessor)).toBe(true);
      expect(firstAccessor.isOpen()).toBe(true);

      // Re-rendering with equal dependency reuses the same open accessor
      const countBeforeRerender = seenAccessors.length;
      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent dep={[1]} />
        </DataClientContext.Provider>,
      );
      expect(seenAccessors.length).toBe(countBeforeRerender + 1);
      expect(seenAccessors[seenAccessors.length - 1]).toBe(firstAccessor);
      expect(openSpy).toHaveBeenCalledTimes(1);
      expect(firstAccessor.isOpen()).toBe(true);

      // Changing dependency closes the old accessor and opens a new one
      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent dep={[2]} />
        </DataClientContext.Provider>,
      );
      const secondAccessor = seenAccessors[seenAccessors.length - 1];
      expect(secondAccessor).not.toBe(firstAccessor);
      expect(openDuringRender).toBe(0);
      expect(openSpy).toHaveBeenCalledTimes(2);
      expect(firstAccessor.isOpen()).toBe(false);
      expect(secondAccessor.isOpen()).toBe(true);

      // Unmounting closes the active accessor
      unmount();
      expect(secondAccessor.isOpen()).toBe(false);
    });

    it('handles NaN dependencies without infinite re-renders and reacts to DataClient change', () => {
      const otherClient = new DataClient(restClient, webSocketClient);
      const seenAccessors: IDataAccessor[] = [];

      const TestComponent = ({dep}: {dep: any[]}) => {
        const accessor = useDataAccessor(dep);
        seenAccessors.push(accessor);
        return null;
      };

      const {rerender, unmount} = render(
        <DataClientContext.Provider value={client}>
          <TestComponent dep={[Number.NaN]} />
        </DataClientContext.Provider>,
      );

      const firstAccessor = seenAccessors[seenAccessors.length - 1];
      expect(seenAccessors.every((a) => a === firstAccessor)).toBe(true);
      expect(firstAccessor.isOpen()).toBe(true);

      const countBeforeRerender = seenAccessors.length;
      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent dep={[Number.NaN]} />
        </DataClientContext.Provider>,
      );
      expect(seenAccessors.length).toBe(countBeforeRerender + 1);
      expect(seenAccessors[seenAccessors.length - 1]).toBe(firstAccessor);
      expect(firstAccessor.isOpen()).toBe(true);

      rerender(
        <DataClientContext.Provider value={otherClient}>
          <TestComponent dep={[Number.NaN]} />
        </DataClientContext.Provider>,
      );
      const secondAccessor = seenAccessors[seenAccessors.length - 1];
      expect(secondAccessor).not.toBe(firstAccessor);
      expect(firstAccessor.isOpen()).toBe(false);
      expect(secondAccessor.isOpen()).toBe(true);

      unmount();
      expect(secondAccessor.isOpen()).toBe(false);
    });
  });

  describe('useDataApiQuery', () => {
    it('fetches API data and refreshes when accessor dependency changes', async () => {
      mock.onGet(rootUrl + 'items/1').reply(200, {items: [{itemid: 1, itemdata: 'first'}]});
      mock.onGet(rootUrl + 'items/2').reply(200, {items: [{itemid: 2, itemdata: 'second'}]});

      const renderedSnapshots: Array<{id: number; resolved: boolean; data: string | null}> = [];

      const TestComponent = observer(({id}: {id: number}) => {
        const accessor = useDataAccessor([id]);
        const query = useDataApiQuery(() => TestItem.getAll(accessor, {id: String(id)}));
        const item = query.getNthOrNull(0);
        renderedSnapshots.push({
          id,
          resolved: query.isResolved(),
          data: item?.itemdata ?? null,
        });
        return (
          <div data-testid="value">
            {query.isResolved() ? (item?.itemdata ?? 'empty') : 'loading'}
          </div>
        );
      });

      const {rerender, unmount, getByTestId} = render(
        <DataClientContext.Provider value={client}>
          <TestComponent id={1} />
        </DataClientContext.Provider>,
      );

      expect(getByTestId('value').textContent).toBe('loading');
      await flushPromisesAndTimers();
      expect(webSocket.parsedSendQueue).toEqual([
        {_id: 1, cmd: 'startConsuming', path: 'items/1/*'},
      ]);
      webSocket.clearSendQueue();
      webSocket.respond(JSON.stringify({_id: 1, msg: 'OK', code: 200}));
      await flushPromisesAndTimers();
      expect(getByTestId('value').textContent).toBe('first');

      renderedSnapshots.length = 0;
      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent id={2} />
        </DataClientContext.Provider>,
      );

      // Committed render for id=2 invalidates old collection and displays loading state
      expect(renderedSnapshots[renderedSnapshots.length - 1]).toEqual({
        id: 2,
        resolved: false,
        data: null,
      });
      expect(getByTestId('value').textContent).toBe('loading');

      await flushPromisesAndTimers();
      expect(webSocket.parsedSendQueue).toEqual([
        {_id: 2, cmd: 'stopConsuming', path: 'items/1/*'},
        {_id: 3, cmd: 'startConsuming', path: 'items/2/*'},
      ]);
      webSocket.clearSendQueue();
      webSocket.respond(JSON.stringify({_id: 3, msg: 'OK', code: 200}));
      await flushPromisesAndTimers();
      expect(getByTestId('value').textContent).toBe('second');

      unmount();
      expect(webSocket.parsedSendQueue).toEqual([
        {_id: 4, cmd: 'stopConsuming', path: 'items/2/*'},
      ]);
    });

    it('closes DataMultiCollection on unmount to avoid leaking MobX reactions', () => {
      const mockClient = new MockDataClient(restClient, webSocketClient);
      mockClient.when('items', {}, [{itemid: 10, itemdata: 'parent'}]);
      mockClient.when('items/10/subitems', {}, [{subid: 20, subdata: 'child'}]);

      const closeSpies: ReturnType<typeof vi.spyOn>[] = [];

      const TestComponent = observer(() => {
        const accessor = useDataAccessor([]);
        const parents = useDataApiQuery(() => TestItem.getAll(accessor));
        const subItems = useDataApiQuery(() => {
          const multi = parents.getRelated((p) => p.getSubItems());
          if (multi instanceof DataMultiCollection) {
            closeSpies.push(vi.spyOn(multi, 'close'));
          }
          return multi;
        });
        return <div data-testid="count">{subItems.getAll().length}</div>;
      });

      const {unmount, getByTestId} = render(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent />
        </DataClientContext.Provider>,
      );

      expect(getByTestId('count').textContent).toBe('1');
      unmount();
      expect(closeSpies.length).toBe(1);
      expect(closeSpies[0]).toHaveBeenCalledTimes(1);
    });
  });

  describe('useDataApiDynamicQuery', () => {
    it('re-queries when dependency array values or length change and closes superseded collections', () => {
      const mockClient = new MockDataClient(restClient, webSocketClient);
      mockClient.when('items', {itemid__eq: [1]}, [{itemid: 1, itemdata: 'one'}]);
      mockClient.when('items', {itemid__eq: [1, 2]}, [
        {itemid: 1, itemdata: 'one'},
        {itemid: 2, itemdata: 'two'},
      ]);

      const collections: DataCollection<TestItem>[] = [];

      const TestComponent = observer(({ids}: {ids: number[]}) => {
        const accessor = useDataAccessor([]);
        const query = useDataApiDynamicQuery(ids, () => {
          const col =
            ids.length === 0
              ? new DataCollection<TestItem>()
              : TestItem.getAll(accessor, {query: {itemid__eq: ids}});
          collections.push(col);
          return col;
        });
        return <div data-testid="items">{query.array.map((i) => i.itemdata).join(',')}</div>;
      });

      const {rerender, unmount, getByTestId} = render(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent ids={[]} />
        </DataClientContext.Provider>,
      );

      expect(getByTestId('items').textContent).toBe('');

      // Re-rendering while still returning an invalid DataCollection does not loop
      rerender(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent ids={[]} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('');

      // Changing to [1] fetches filter=[1]
      rerender(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent ids={[1]} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('one');
      const col1 = collections[collections.length - 1];
      expect(col1.isOpen).toBe(true);

      // Changing dependency array length [1] -> [1, 2] fetches new query and closes col1
      rerender(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent ids={[1, 2]} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('one,two');
      const col2 = collections[collections.length - 1];
      expect(col1.isOpen).toBe(false);
      expect(col2.isOpen).toBe(true);

      unmount();
      expect(col2.isOpen).toBe(false);
    });

    it('re-evaluates invalid placeholder collections when non-dependency readiness changes', () => {
      const mockClient = new MockDataClient(restClient, webSocketClient);
      mockClient.when('items', {itemid__eq: []}, [{itemid: 9, itemdata: 'ready-item'}]);

      const TestComponent = observer(({ready, ids}: {ready: boolean; ids: number[]}) => {
        const accessor = useDataAccessor([]);
        const query = useDataApiDynamicQuery(ids, () => {
          if (!ready) {
            const empty = new DataCollection<TestItem>();
            empty.resolved = true;
            return empty;
          }
          return TestItem.getAll(accessor, {query: {itemid__eq: ids}});
        });
        return <div data-testid="items">{query.array.map((i) => i.itemdata).join(',')}</div>;
      });

      const {rerender, getByTestId} = render(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent ready={false} ids={[]} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('');

      // Dependency array `ids` stays [], but `ready` flips to true -> invalid placeholder refreshes
      rerender(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent ready={true} ids={[]} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('ready-item');
    });

    it('supports useDataApiSingleElementQuery and useDataApiSinglePropertiesQuery', async () => {
      mock.onGet(rootUrl + 'items/1/subitems').reply(200, {
        subitems: [{subid: 5, subdata: 'sub-5'}],
      });
      mock.onGet(rootUrl + 'items/1/properties').reply(200, {
        properties: [{propA: 'valA'}],
      });

      const TestComponent = observer(({hasItem}: {hasItem: boolean}) => {
        const accessor = useDataAccessor([]);
        const item = hasItem ? new TestItem(accessor, {itemid: 1, itemdata: 'one'}) : null;
        const subQuery = useDataApiSingleElementQuery(item, [], (el) => el.getSubItems());
        const propsQuery = useDataApiSinglePropertiesQuery(item, [], (el) => el.getProperties());
        return (
          <div data-testid="result">
            {subQuery.array.map((s) => s.subdata).join(',')}|{propsQuery.get('propA') ?? 'none'}
          </div>
        );
      });

      const {rerender, getByTestId} = render(
        <DataClientContext.Provider value={client}>
          <TestComponent hasItem={false} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('result').textContent).toBe('|none');

      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent hasItem={true} />
        </DataClientContext.Provider>,
      );
      await flushPromisesAndTimers();
      webSocket.respond(JSON.stringify({_id: 1, msg: 'OK', code: 200}));
      webSocket.respond(JSON.stringify({_id: 2, msg: 'OK', code: 200}));
      await flushPromisesAndTimers();

      expect(getByTestId('result').textContent).toBe('sub-5|valA');
    });
  });

  describe('useDataApiDynamicQueryResolved', () => {
    it('retains previous collection until replacement query resolves, even across rapid updates', async () => {
      const deferred1 = createDeferred<{items: any[]}>();
      const deferred2 = createDeferred<{items: any[]}>();
      const deferred3 = createDeferred<{items: any[]}>();

      mock
        .onGet(rootUrl + 'items', {params: {limit: 1}})
        .reply(() => deferred1.promise.then((d) => [200, d]));
      mock
        .onGet(rootUrl + 'items', {params: {limit: 2}})
        .reply(() => deferred2.promise.then((d) => [200, d]));
      mock
        .onGet(rootUrl + 'items', {params: {limit: 3}})
        .reply(() => deferred3.promise.then((d) => [200, d]));

      const createdCollections: DataCollection<TestItem>[] = [];

      const TestComponent = observer(({limit}: {limit: number}) => {
        const accessor = useDataAccessor([]);
        const query = useDataApiDynamicQueryResolved([limit], () => {
          const col = TestItem.getAll(accessor, {query: {limit}});
          createdCollections.push(col);
          return col;
        });
        return (
          <div data-testid="items">
            {query.isResolved() ? query.array.map((i) => i.itemdata).join(',') : 'loading'}
          </div>
        );
      });

      const {rerender, unmount, getByTestId} = render(
        <DataClientContext.Provider value={client}>
          <TestComponent limit={1} />
        </DataClientContext.Provider>,
      );

      expect(getByTestId('items').textContent).toBe('loading');
      await flushPromisesAndTimers();
      webSocket.respond(JSON.stringify({_id: 1, msg: 'OK', code: 200}));
      deferred1.resolve({items: [{itemid: 1, itemdata: 'a'}]});
      await flushPromisesAndTimers();

      expect(getByTestId('items').textContent).toBe('a');
      const col1 = createdCollections[0];
      expect(col1.isOpen).toBe(true);

      // Update limit to 2: col1 remains displayed while col2 is pending
      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent limit={2} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('a');
      expect(col1.isOpen).toBe(true);
      const col2 = createdCollections[1];
      expect(col2.isOpen).toBe(true);

      // Update limit to 3 before col2 resolves: col2 is closed, col1 still displayed
      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent limit={3} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('a');
      expect(col1.isOpen).toBe(true);
      expect(col2.isOpen).toBe(false);
      const col3 = createdCollections[2];
      expect(col3.isOpen).toBe(true);

      // Resolve col3 -> col3 replaces col1, and col1 is closed
      deferred3.resolve({
        items: [
          {itemid: 1, itemdata: 'a'},
          {itemid: 2, itemdata: 'b'},
          {itemid: 3, itemdata: 'c'},
        ],
      });
      await flushPromisesAndTimers();

      expect(getByTestId('items').textContent).toBe('a,b,c');
      expect(col1.isOpen).toBe(false);
      expect(col3.isOpen).toBe(true);

      unmount();
      expect(col3.isOpen).toBe(false);
    });

    it('updates non-observer consumers when pending query resolves and closes pending on unmount', async () => {
      const deferred1 = createDeferred<{items: any[]}>();
      const deferred2 = createDeferred<{items: any[]}>();
      const deferred3 = createDeferred<{items: any[]}>();

      mock
        .onGet(rootUrl + 'items', {params: {limit: 1}})
        .reply(() => deferred1.promise.then((d) => [200, d]));
      mock
        .onGet(rootUrl + 'items', {params: {limit: 2}})
        .reply(() => deferred2.promise.then((d) => [200, d]));
      mock
        .onGet(rootUrl + 'items', {params: {limit: 3}})
        .reply(() => deferred3.promise.then((d) => [200, d]));

      const createdCollections: DataCollection<TestItem>[] = [];

      const NonObserverComponent = ({limit}: {limit: number}) => {
        const accessor = useDataAccessor([]);
        const query = useDataApiDynamicQueryResolved([limit], () => {
          const col = TestItem.getAll(accessor, {query: {limit}});
          createdCollections.push(col);
          return col;
        });
        return (
          <div data-testid="items">
            {query.isResolved() ? query.array.map((i) => i.itemdata).join(',') : 'loading'}
          </div>
        );
      };

      const {rerender, unmount, getByTestId} = render(
        <DataClientContext.Provider value={client}>
          <NonObserverComponent limit={1} />
        </DataClientContext.Provider>,
      );

      await flushPromisesAndTimers();
      webSocket.respond(JSON.stringify({_id: 1, msg: 'OK', code: 200}));
      deferred1.resolve({items: [{itemid: 1, itemdata: 'first'}]});
      await flushPromisesAndTimers();

      // Switch to limit=2 while wrapped in a non-observer component
      rerender(
        <DataClientContext.Provider value={client}>
          <NonObserverComponent limit={2} />
        </DataClientContext.Provider>,
      );
      const col1 = createdCollections[0];
      const col2 = createdCollections[1];
      expect(col1.isOpen).toBe(true);
      expect(col2.isOpen).toBe(true);

      deferred2.resolve({items: [{itemid: 2, itemdata: 'second'}]});
      await flushPromisesAndTimers();

      expect(getByTestId('items').textContent).toBe('second');
      expect(col1.isOpen).toBe(false);
      expect(col2.isOpen).toBe(true);

      // Start another pending query and unmount before it resolves: both active and pending close
      rerender(
        <DataClientContext.Provider value={client}>
          <NonObserverComponent limit={3} />
        </DataClientContext.Provider>,
      );
      const col3 = createdCollections[2];
      expect(col2.isOpen).toBe(true);
      expect(col3.isOpen).toBe(true);

      unmount();
      expect(col2.isOpen).toBe(false);
      expect(col3.isOpen).toBe(false);
    });

    it('switches immediately when replacement query is already synchronously resolved', () => {
      const mockClient = new MockDataClient(restClient, webSocketClient);
      mockClient.when('items', {limit: 1}, [{itemid: 1, itemdata: 'first'}]);
      mockClient.when('items', {limit: 2}, [{itemid: 2, itemdata: 'second'}]);

      const createdCollections: DataCollection<TestItem>[] = [];

      const TestComponent = observer(({limit}: {limit: number}) => {
        const accessor = useDataAccessor([]);
        const query = useDataApiDynamicQueryResolved([limit], () => {
          const col = TestItem.getAll(accessor, {query: {limit}});
          createdCollections.push(col);
          return col;
        });
        return <div data-testid="items">{query.array.map((i) => i.itemdata).join(',')}</div>;
      });

      const {rerender, getByTestId} = render(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent limit={1} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('first');
      expect(createdCollections[0].isOpen).toBe(true);

      rerender(
        <DataClientContext.Provider value={mockClient}>
          <TestComponent limit={2} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('items').textContent).toBe('second');
      expect(createdCollections[0].isOpen).toBe(false);
      expect(createdCollections[1].isOpen).toBe(true);
    });

    it('replaces collection immediately when accessor becomes invalid', async () => {
      const deferred1 = createDeferred<{items: any[]}>();
      const deferred2 = createDeferred<{items: any[]}>();

      mock.onGet(rootUrl + 'items/1').reply(() => deferred1.promise.then((d) => [200, d]));
      mock.onGet(rootUrl + 'items/2').reply(() => deferred2.promise.then((d) => [200, d]));

      const TestComponent = observer(({id}: {id: number}) => {
        const accessor = useDataAccessor([id]);
        const query = useDataApiDynamicQueryResolved([], () =>
          TestItem.getAll(accessor, {id: String(id)}),
        );
        const item = query.getNthOrNull(0);
        return (
          <div data-testid="item">
            {query.isResolved() ? (item?.itemdata ?? 'empty') : 'loading'}
          </div>
        );
      });

      const {rerender, getByTestId} = render(
        <DataClientContext.Provider value={client}>
          <TestComponent id={1} />
        </DataClientContext.Provider>,
      );

      await flushPromisesAndTimers();
      webSocket.respond(JSON.stringify({_id: 1, msg: 'OK', code: 200}));
      deferred1.resolve({items: [{itemid: 1, itemdata: 'first'}]});
      await flushPromisesAndTimers();
      expect(getByTestId('item').textContent).toBe('first');

      rerender(
        <DataClientContext.Provider value={client}>
          <TestComponent id={2} />
        </DataClientContext.Provider>,
      );
      expect(getByTestId('item').textContent).toBe('loading');

      await flushPromisesAndTimers();
      webSocket.respond(JSON.stringify({_id: 3, msg: 'OK', code: 200}));
      deferred2.resolve({items: [{itemid: 2, itemdata: 'second'}]});
      await flushPromisesAndTimers();
      expect(getByTestId('item').textContent).toBe('second');
    });
  });

  describe('StrictMode and render purity', () => {
    it('keeps accessor open after StrictMode remount and never calls open or close during render', () => {
      let isRendering = false;
      let openDuringRender = 0;
      let closeDuringRender = 0;
      const openedAccessors: IDataAccessor[] = [];

      const origOpen = client.open.bind(client);
      vi.spyOn(client, 'open').mockImplementation(() => {
        if (isRendering) {
          openDuringRender += 1;
        }
        const inner = origOpen();
        const origClose = inner.close.bind(inner);
        vi.spyOn(inner, 'close').mockImplementation(() => {
          if (isRendering) {
            closeDuringRender += 1;
          }
          origClose();
        });
        openedAccessors.push(inner);
        return inner;
      });

      const TestComponent = ({dep}: {dep: number}) => {
        isRendering = true;
        try {
          const accessor = useDataAccessor([dep]);
          return <div data-testid="open">{String(accessor.isOpen())}</div>;
        } finally {
          isRendering = false;
        }
      };

      const {rerender, unmount, getByTestId} = render(
        <StrictMode>
          <DataClientContext.Provider value={client}>
            <TestComponent dep={1} />
          </DataClientContext.Provider>
        </StrictMode>,
      );

      expect(openDuringRender).toBe(0);
      expect(closeDuringRender).toBe(0);
      expect(getByTestId('open').textContent).toBe('true');
      // StrictMode double-invokes subscribe/unsubscribe/subscribe on mount, leaving exactly one active open accessor
      expect(openedAccessors.filter((a) => a.isOpen())).toHaveLength(1);

      rerender(
        <StrictMode>
          <DataClientContext.Provider value={client}>
            <TestComponent dep={2} />
          </DataClientContext.Provider>
        </StrictMode>,
      );

      expect(openDuringRender).toBe(0);
      expect(closeDuringRender).toBe(0);
      expect(getByTestId('open').textContent).toBe('true');
      expect(openedAccessors.filter((a) => a.isOpen())).toHaveLength(1);

      unmount();
      expect(openDuringRender).toBe(0);
      expect(closeDuringRender).toBe(0);
      expect(openedAccessors.every((a) => !a.isOpen())).toBe(true);
    });

    it('does not leak collections or invoke query callbacks during render in StrictMode', async () => {
      mock.onGet(rootUrl + 'items', {params: {limit: 1}}).reply(200, {
        items: [{itemid: 1, itemdata: 'one'}],
      });
      mock.onGet(rootUrl + 'items', {params: {limit: 2}}).reply(200, {
        items: [{itemid: 2, itemdata: 'two'}],
      });

      let isRendering = false;
      let callbacksDuringRender = 0;
      const createdCollections: DataCollection<TestItem>[] = [];

      const TestComponent = observer(({limit}: {limit: number}) => {
        isRendering = true;
        try {
          const accessor = useDataAccessor([]);
          const apiQuery = useDataApiQuery(() => {
            if (isRendering) {
              callbacksDuringRender += 1;
            }
            return TestItem.getAll(accessor);
          });
          const dynamicQuery = useDataApiDynamicQuery([limit], () => {
            if (isRendering) {
              callbacksDuringRender += 1;
            }
            const col = TestItem.getAll(accessor, {query: {limit}});
            createdCollections.push(col);
            return col;
          });
          const item = dynamicQuery.getNthOrNull(0);
          return (
            <div data-testid="result">
              {apiQuery.isValid() ? 'valid' : 'invalid'}:
              {dynamicQuery.isResolved() ? (item?.itemdata ?? 'empty') : 'loading'}
            </div>
          );
        } finally {
          isRendering = false;
        }
      });

      // Also provide a mock for the parameterless TestItem.getAll(accessor)
      mock.onGet(rootUrl + 'items').reply(200, {items: []});

      const {rerender, unmount, getByTestId} = render(
        <StrictMode>
          <DataClientContext.Provider value={client}>
            <TestComponent limit={1} />
          </DataClientContext.Provider>
        </StrictMode>,
      );

      expect(callbacksDuringRender).toBe(0);
      await flushPromisesAndTimers();
      for (const msg of webSocket.parsedSendQueue) {
        if (msg.cmd === 'startConsuming') {
          webSocket.respond(JSON.stringify({_id: msg._id, msg: 'OK', code: 200}));
        }
      }
      webSocket.clearSendQueue();
      await flushPromisesAndTimers();
      expect(getByTestId('result').textContent).toBe('valid:one');
      // Only one dynamic collection should remain open after StrictMode remount
      expect(createdCollections.filter((c) => c.isOpen)).toHaveLength(1);

      rerender(
        <StrictMode>
          <DataClientContext.Provider value={client}>
            <TestComponent limit={2} />
          </DataClientContext.Provider>
        </StrictMode>,
      );

      expect(callbacksDuringRender).toBe(0);
      await flushPromisesAndTimers();
      for (const msg of webSocket.parsedSendQueue) {
        if (msg.cmd === 'startConsuming') {
          webSocket.respond(JSON.stringify({_id: msg._id, msg: 'OK', code: 200}));
        }
      }
      webSocket.clearSendQueue();
      await flushPromisesAndTimers();
      expect(getByTestId('result').textContent).toBe('valid:two');
      expect(createdCollections.filter((c) => c.isOpen)).toHaveLength(1);

      unmount();
      expect(createdCollections.every((c) => !c.isOpen)).toBe(true);
    });

    it('closes active and pending collections without leaks in StrictMode for useDataApiDynamicQueryResolved', async () => {
      const deferred1 = createDeferred<{items: any[]}>();
      const deferred2 = createDeferred<{items: any[]}>();

      mock
        .onGet(rootUrl + 'items', {params: {limit: 1}})
        .reply(() => deferred1.promise.then((d) => [200, d]));
      mock
        .onGet(rootUrl + 'items', {params: {limit: 2}})
        .reply(() => deferred2.promise.then((d) => [200, d]));

      let isRendering = false;
      let callbacksDuringRender = 0;
      const createdCollections: DataCollection<TestItem>[] = [];

      const TestComponent = observer(({limit}: {limit: number}) => {
        isRendering = true;
        try {
          const accessor = useDataAccessor([]);
          const query = useDataApiDynamicQueryResolved([limit], () => {
            if (isRendering) {
              callbacksDuringRender += 1;
            }
            const col = TestItem.getAll(accessor, {query: {limit}});
            createdCollections.push(col);
            return col;
          });
          const item = query.getNthOrNull(0);
          return (
            <div data-testid="resolved">
              {query.isResolved() ? (item?.itemdata ?? 'empty') : 'loading'}
            </div>
          );
        } finally {
          isRendering = false;
        }
      });

      const {rerender, unmount, getByTestId} = render(
        <StrictMode>
          <DataClientContext.Provider value={client}>
            <TestComponent limit={1} />
          </DataClientContext.Provider>
        </StrictMode>,
      );

      expect(callbacksDuringRender).toBe(0);
      expect(createdCollections.filter((c) => c.isOpen)).toHaveLength(1);

      await flushPromisesAndTimers();
      for (const msg of webSocket.parsedSendQueue) {
        if (msg.cmd === 'startConsuming') {
          webSocket.respond(JSON.stringify({_id: msg._id, msg: 'OK', code: 200}));
        }
      }
      webSocket.clearSendQueue();
      deferred1.resolve({items: [{itemid: 1, itemdata: 'first'}]});
      await flushPromisesAndTimers();
      expect(getByTestId('resolved').textContent).toBe('first');

      rerender(
        <StrictMode>
          <DataClientContext.Provider value={client}>
            <TestComponent limit={2} />
          </DataClientContext.Provider>
        </StrictMode>,
      );

      expect(callbacksDuringRender).toBe(0);
      // Old active collection remains displayed while replacement pending collection stays open
      expect(getByTestId('resolved').textContent).toBe('first');
      expect(createdCollections.filter((c) => c.isOpen)).toHaveLength(2);

      // Unmount while pending collection is still unresolved: both must close cleanly
      unmount();
      expect(createdCollections.every((c) => !c.isOpen)).toBe(true);
    });
  });
});

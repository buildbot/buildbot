/*
  This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the
  MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

  Copyright Buildbot Team Members
*/

import {createContext, useContext, useEffect, useRef, useState, useSyncExternalStore} from 'react';
import {DataClient} from './DataClient';
import {IDataAccessor} from './DataAccessor';
import {DataCollection, IDataCollection} from './DataCollection';
import {IObservableArray, IReactionDisposer, observable, when} from 'mobx';
import {BaseClass} from './classes/BaseClass';
import {DataPropertiesCollection} from './DataPropertiesCollection';
import {IDataDescriptor} from './classes/DataDescriptor';
import {ControlParams, Query, RequestQuery} from './DataQuery';
import {CancellablePromise} from '../util/CancellablePromise';

// The default value is not used as the context is injected
export const DataClientContext = createContext<DataClient>(undefined as any);

type StoreListener = () => void;

class ManagedDataAccessor implements IDataAccessor {
  private readonly dataClient: DataClient;
  private inner: IDataAccessor | null = null;
  private listeners = new Set<StoreListener>();
  private openState = false;

  constructor(dataClient: DataClient) {
    this.dataClient = dataClient;
  }

  subscribe = (listener: StoreListener): (() => void) => {
    this.listeners.add(listener);
    if (this.inner === null || !this.inner.isOpen()) {
      this.inner = this.dataClient.open();
      this.openState = true;
      this.notify();
    }
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0) {
        this.close();
      }
    };
  };

  getSnapshot = (): boolean => {
    return this.openState;
  };

  private notify() {
    for (const listener of this.listeners) {
      listener();
    }
  }

  registerCollection(c: IDataCollection) {
    this.inner?.registerCollection(c);
  }

  unregisterCollection(c: IDataCollection) {
    this.inner?.unregisterCollection(c);
  }

  isOpen() {
    return this.inner !== null && this.inner.isOpen();
  }

  close() {
    if (this.inner !== null) {
      this.inner.close();
      this.inner = null;
    }
    if (this.openState) {
      this.openState = false;
    }
  }

  get<DataType extends BaseClass>(
    endpoint: string,
    query: RequestQuery,
    descriptor: IDataDescriptor<DataType>,
  ): DataCollection<DataType> {
    if (this.inner === null) {
      return new DataCollection<DataType>();
    }
    return this.inner.get(endpoint, query, descriptor);
  }

  getProperties(endpoint: string, query: RequestQuery): DataPropertiesCollection {
    if (this.inner === null) {
      return new DataPropertiesCollection();
    }
    return this.inner.getProperties(endpoint, query);
  }

  getRaw(endpoint: string, query: Query): CancellablePromise<any> {
    if (this.inner === null) {
      throw Error('Accessor is not open');
    }
    return this.inner.getRaw(endpoint, query);
  }

  control(endpoint: string, method: string, params: ControlParams): Promise<any> {
    if (this.inner === null) {
      throw Error('Accessor is not open');
    }
    return this.inner.control(endpoint, method, params);
  }
}

export function useDataAccessor(dependency: any[]): IDataAccessor {
  const dataClient = useContext(DataClientContext);

  const [state, setState] = useState<{
    dataClient: DataClient;
    dependency: any[];
    accessor: ManagedDataAccessor;
  }>(() => ({
    dataClient,
    dependency: [...dependency],
    accessor: new ManagedDataAccessor(dataClient),
  }));

  let accessor = state.accessor;
  if (state.dataClient !== dataClient || !arrayElementsEqual(dependency, state.dependency)) {
    accessor = new ManagedDataAccessor(dataClient);
    setState({
      dataClient,
      dependency: [...dependency],
      accessor,
    });
  }

  useSyncExternalStore(accessor.subscribe, accessor.getSnapshot);

  return accessor;
}

export function useDataApiQuery<Collection extends IDataCollection>(
  callback: () => Collection,
): Collection {
  return useDataApiDynamicQuery([], callback);
}

function arrayElementsEqual(a: any[], b: any[]) {
  if (a.length !== b.length) {
    return false;
  }
  for (let i = 0; i < a.length; ++i) {
    if (!Object.is(a[i], b[i])) {
      return false;
    }
  }
  return true;
}

const emptyObservableArray = observable.array<any>([]);
const emptyObservableMap = observable.map<string, any>();

const emptyCollectionPlaceholder: any = {
  resolved: false,
  isOpen: false,
  array: emptyObservableArray,
  byId: emptyObservableMap,
  properties: emptyObservableMap,
  byParentId: emptyObservableMap,
  sortedParentIds: emptyObservableArray,
  isValid: () => false,
  isResolved: () => false,
  subscribe: () => Promise.resolve(),
  initial: () => {},
  close: () => {},
  getRelated: () => emptyCollectionPlaceholder,
  getRelatedProperties: () => emptyCollectionPlaceholder,
  getRelatedOfFiltered: () => emptyCollectionPlaceholder,
  getNthOrNull: () => null,
  getByIdOrNull: () => null,
  getNthOfParentOrNull: () => null,
  getAll: () => [],
  getParentCollectionOrEmpty: () => emptyCollectionPlaceholder,
  get: () => undefined,
  has: () => false,
};

type QuerySnapshot<Collection extends IDataCollection> = {
  dependency: any[] | null;
  collection: Collection;
};

class QueryStore<Collection extends IDataCollection> {
  private readonly waitForResolved: boolean;
  private dependency: any[] | null = null;
  private activeCollection: Collection | null = null;
  private activeWasValid = false;
  private pendingCollection: Collection | null = null;
  private pendingDisposer: IReactionDisposer | null = null;
  private listeners = new Set<StoreListener>();
  private subscribed = false;
  private snapshot: QuerySnapshot<Collection> = {
    dependency: null,
    collection: emptyCollectionPlaceholder as Collection,
  };

  constructor(waitForResolved: boolean) {
    this.waitForResolved = waitForResolved;
  }

  subscribe = (listener: StoreListener): (() => void) => {
    this.listeners.add(listener);
    this.subscribed = true;
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0) {
        this.subscribed = false;
        this.reset();
      }
    };
  };

  getSnapshot = (): QuerySnapshot<Collection> => {
    return this.snapshot;
  };

  private notify() {
    for (const listener of this.listeners) {
      listener();
    }
  }

  private disposePendingWatch() {
    if (this.pendingDisposer !== null) {
      this.pendingDisposer();
      this.pendingDisposer = null;
    }
  }

  private reset() {
    this.disposePendingWatch();
    this.pendingCollection?.close();
    this.pendingCollection = null;
    this.activeCollection?.close();
    this.activeCollection = null;
    this.activeWasValid = false;
    this.dependency = null;
    this.snapshot = {
      dependency: null,
      collection: emptyCollectionPlaceholder as Collection,
    };
  }

  private setActive(dependency: any[], collection: Collection) {
    this.dependency = [...dependency];
    this.activeCollection = collection;
    this.activeWasValid = collection.isValid();
    this.snapshot = {
      dependency: this.dependency,
      collection,
    };
    this.notify();
  }

  sync(dependency: any[], callback: () => Collection) {
    if (!this.subscribed) {
      return;
    }

    if (this.dependency === null) {
      this.setActive(dependency, callback());
      return;
    }

    const dependencyChanged = !arrayElementsEqual(dependency, this.dependency);
    const activeValid = this.activeCollection !== null && this.activeCollection.isValid();

    if (dependencyChanged || !activeValid) {
      const newCollection = callback();

      if (!this.waitForResolved || !activeValid) {
        this.disposePendingWatch();
        this.pendingCollection?.close();
        this.pendingCollection = null;

        if (dependencyChanged || newCollection.isValid() || this.activeWasValid) {
          this.activeCollection?.close();
          this.setActive(dependency, newCollection);
        }
        return;
      }

      this.disposePendingWatch();
      this.pendingCollection?.close();
      this.pendingCollection = null;
      this.dependency = [...dependency];

      if (newCollection.isResolved()) {
        this.activeCollection?.close();
        this.setActive(dependency, newCollection);
        return;
      }

      this.pendingCollection = newCollection;
      this.pendingDisposer = when(
        () => newColIsResolved(newCollection),
        () => {
          if (this.pendingCollection !== newCollection) {
            return;
          }
          this.pendingDisposer = null;
          this.pendingCollection = null;
          this.activeCollection?.close();
          this.setActive(this.dependency!, newCollection);
        },
      );
      this.snapshot = {
        dependency: this.dependency,
        collection: this.activeCollection!,
      };
      this.notify();
    } else if (this.pendingCollection !== null && this.pendingCollection.isResolved()) {
      const resolved = this.pendingCollection;
      this.disposePendingWatch();
      this.pendingCollection = null;
      this.activeCollection?.close();
      this.setActive(this.dependency, resolved);
    }
  }
}

function newColIsResolved(col: IDataCollection): boolean {
  return col.isResolved();
}

function useQueryStore<Collection extends IDataCollection>(
  dependency: any[],
  callback: () => Collection,
  waitForResolved: boolean,
): Collection {
  const storeRef = useRef<QueryStore<Collection> | null>(null);
  const [store] = useState(() => new QueryStore<Collection>(waitForResolved));

  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot);

  useEffect(() => {
    storeRef.current = store;
    storeRef.current.sync(dependency, callback);
  });

  if (
    !waitForResolved &&
    snapshot.dependency !== null &&
    !arrayElementsEqual(dependency, snapshot.dependency)
  ) {
    return emptyCollectionPlaceholder as Collection;
  }

  return snapshot.collection;
}

export function useDataApiDynamicQuery<Collection extends IDataCollection>(
  dependency: any[],
  callback: () => Collection,
): Collection {
  return useQueryStore(dependency, callback, false);
}

// The difference between this function and useDataApiDynamicQuery() is that
// useDataApiDynamicQuery() will return empty collection whenever it is refreshed whereas
// this function will wait until the replacement query is resolved.
export function useDataApiDynamicQueryResolved<Collection extends IDataCollection>(
  dependency: any[],
  callback: () => Collection,
): Collection {
  return useQueryStore(dependency, callback, true);
}

export function useDataApiSingleElementQuery<T extends BaseClass, U extends BaseClass>(
  el: T | null,
  dependencies: any[],
  callback: (el: T) => DataCollection<U>,
): DataCollection<U> {
  return useDataApiDynamicQuery([el === null, ...dependencies], () =>
    el === null ? new DataCollection<U>() : callback(el),
  );
}

export function useDataApiSinglePropertiesQuery<T extends BaseClass>(
  el: T | null,
  dependencies: any[],
  callback: (el: T) => DataPropertiesCollection,
): DataPropertiesCollection {
  return useDataApiDynamicQuery([el === null, ...dependencies], () =>
    el === null ? new DataPropertiesCollection() : callback(el),
  );
}

export function findOrNull<T>(array: IObservableArray<T>, filter: (el: T) => boolean): T | null {
  for (const el of array) {
    if (filter(el)) {
      return el;
    }
  }
  return null;
}

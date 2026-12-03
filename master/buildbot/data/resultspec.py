# This file is part of Buildbot.  Buildbot is free software: you can
# redistribute it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation, version 2.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE.  See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program; if not, write to the Free Software Foundation, Inc., 51
# Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# Copyright Buildbot Team Members

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING
from typing import Any

import sqlalchemy as sa
from twisted.python import log

from buildbot.data import base

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Generator
    from collections.abc import Iterable
    from collections.abc import Sequence

    from sqlalchemy.engine import Connection
    from sqlalchemy.sql.selectable import Select


class NotSupportedFieldTypeError(TypeError):
    def __init__(self, data: Any, *args: object) -> None:
        super().__init__(
            (f"Unsupported data type '{type(data)}': must be an instance of Dict or a Dataclass."),
            *args,
        )


def _data_getter(d: dict[str, Any] | object, fld: bytes | str) -> Any:
    if isinstance(d, dict):
        return d[fld]  # type: ignore[index]
    if dataclasses.is_dataclass(d):
        try:
            return getattr(d, fld)  # type: ignore[arg-type]
        except AttributeError as e:
            # backward compatibility when only dict was allowed
            raise KeyError(*e.args) from e

    raise NotSupportedFieldTypeError(d)


class FieldBase:
    """
    This class implements a basic behavior
    to wrap value into a `Field` instance

    """

    __slots__ = ['field', 'op', 'values']

    singular_operators = {
        'eq': lambda d, v: d == v[0],
        'ne': lambda d, v: d != v[0],
        'lt': lambda d, v: d < v[0],
        'le': lambda d, v: d <= v[0],
        'gt': lambda d, v: d > v[0],
        'ge': lambda d, v: d >= v[0],
        'contains': lambda d, v: v[0] in d,
        'in': lambda d, v: d in v,
        'notin': lambda d, v: d not in v,
    }

    singular_operators_sql = {
        'eq': lambda d, v: d == v[0],
        'ne': lambda d, v: d != v[0],
        'lt': lambda d, v: d < v[0],
        'le': lambda d, v: d <= v[0],
        'gt': lambda d, v: d > v[0],
        'ge': lambda d, v: d >= v[0],
        'contains': lambda d, v: d.contains(v[0]),
        # only support string values, because currently there are no queries against lists in SQL
        'in': lambda d, v: d.in_(v),
        'notin': lambda d, v: d.notin_(v),
    }

    plural_operators = {
        'eq': lambda d, v: d in v,
        'ne': lambda d, v: d not in v,
        'contains': lambda d, v: len(set(v).intersection(set(d))) > 0,
        'in': lambda d, v: d in v,
        'notin': lambda d, v: d not in v,
    }

    plural_operators_sql = {
        'eq': lambda d, v: d.in_(v),
        'ne': lambda d, v: d.notin_(v),
        'contains': lambda d, vs: sa.or_(*[d.contains(v) for v in vs]),
        'in': lambda d, v: d.in_(v),
        'notin': lambda d, v: d.notin_(v),
        # sqlalchemy v0.8's or_ cannot take generator arguments, so this has to be manually expanded
        # only support string values, because currently there are no queries against lists in SQL
    }

    def __init__(self, field: bytes | str, op: str, values: Sequence[Any] | set[Any]):
        self.field = field
        self.op = op
        self.values: Sequence[Any] | set[Any] = values
        # `str` is a Sequence as well...
        assert not isinstance(values, str)

    def getOperator(self, sqlMode: bool = False) -> Callable[..., Any]:
        v = self.values
        if len(v) == 1:
            if sqlMode:
                ops = self.singular_operators_sql
            else:
                ops = self.singular_operators
        else:
            if sqlMode:
                ops = self.plural_operators_sql
            else:
                ops = self.plural_operators
            v = set(v)
        return ops[self.op]

    def apply(self, data: Iterable[Any]) -> Generator[Any, None, None]:
        fld = self.field
        v = self.values
        f = self.getOperator()
        return (d for d in data if f(_data_getter(d, fld), v))

    def __repr__(self) -> str:
        return f"resultspec.{self.__class__.__name__}({self.field!r},{self.op!r},{self.values})"

    def __eq__(self, b: object) -> bool:
        for i in self.__slots__:
            if getattr(self, i) != getattr(b, i):
                return False
        return True

    def __hash__(self) -> int:
        return hash(tuple(getattr(self, s) for s in self.__slots__))

    def __ne__(self, b: object) -> bool:
        return not self == b


class Property(FieldBase):
    """
    Wraps ``property`` type value(s)

    """


class Filter(FieldBase):
    """
    Wraps ``filter`` type value(s)

    """


class NoneComparator:
    """
    Object which wraps 'None' when doing comparisons in sorted().
    '> None' and '< None' are not supported
    in Python 3.
    """

    def __init__(self, value: Any) -> None:
        self.value = value

    def __lt__(self, other: NoneComparator) -> bool:
        if self.value is None and other.value is None:
            return False
        elif self.value is None:
            return True
        elif other.value is None:
            return False
        return self.value < other.value

    def __eq__(self, other: object) -> bool:
        return self.value == other.value  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash(self.value)

    def __ne__(self, other: object) -> bool:
        return self.value != other.value  # type: ignore[attr-defined]

    def __gt__(self, other: NoneComparator) -> bool:
        if self.value is None and other.value is None:
            return False
        elif self.value is None:
            return False
        elif other.value is None:
            return True
        return self.value > other.value


class ReverseComparator:
    """
    Object which swaps '<' and '>' so
    instead of a < b, it does b < a,
    and instead of a > b, it does b > a.
    This can be used in reverse comparisons.
    """

    def __init__(self, value: NoneComparator) -> None:
        self.value = value

    def __lt__(self, other: ReverseComparator) -> bool:
        return other.value < self.value

    def __eq__(self, other: object) -> bool:
        return other.value == self.value  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash(self.value)

    def __ne__(self, other: object) -> bool:
        return other.value != self.value  # type: ignore[attr-defined]

    def __gt__(self, other: ReverseComparator) -> bool:
        return other.value > self.value


class ResultSpec:
    __slots__ = ['fieldMapping', 'fields', 'filters', 'limit', 'offset', 'order', 'properties']

    def __init__(
        self,
        filters: Iterable[Filter] | None = None,
        fields: Iterable[str] | None = None,
        properties: Iterable[Property] | None = None,
        order: Iterable[str] | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> None:
        self.filters = list(filters) if filters is not None else []
        self.properties = list(properties) if properties is not None else []
        self.fields = fields
        self.order = order
        self.limit = limit
        self.offset = offset
        self.fieldMapping: dict[str, str] = {}

    def __repr__(self) -> str:
        return (
            f"ResultSpec(**{{'filters': {self.filters}, 'fields': {self.fields}, "
            f"'properties': {self.properties}, 'order': {self.order}, 'limit': {self.limit}, "
            f"'offset': {self.offset}" + "})"
        )

    def __eq__(self, b: object) -> bool:
        for i in ['filters', 'fields', 'properties', 'order', 'limit', 'offset']:
            if getattr(self, i) != getattr(b, i):
                return False
        return True

    def __hash__(self) -> int:
        return hash((
            self.filters,
            self.fields,
            self.properties,
            self.order,
            self.limit,
            self.offset,
        ))

    def __ne__(self, b: object) -> bool:
        return not self == b

    def popProperties(self) -> Sequence[Any]:
        values: Sequence[Any] = []
        for p in self.properties:
            if p.field == b'property' and p.op == 'eq':
                self.properties.remove(p)
                values = p.values  # type: ignore[assignment]
                break
        return values

    def popFilter(self, field: str, op: str) -> Sequence[Any] | None:
        for f in self.filters:
            if f.field == field and f.op == op:
                self.filters.remove(f)
                return f.values  # type: ignore[return-value]
        return None

    def popOneFilter(self, field: str, op: str) -> Any:
        v = self.popFilter(field, op)
        return v[0] if v is not None else None

    def _pop_single_value_filter(self, field: str, op: str) -> tuple[bool, Any]:
        f = next((f for f in self.filters if f.field == field and f.op == op), None)
        # not a single value, act as not found
        if f is None or len(f.values) != 1:
            return False, None
        self.filters.remove(f)
        (value,) = f.values
        return True, value

    def popBooleanFilter(self, field: str) -> bool | None:
        found, value = self._pop_single_value_filter(field, 'eq')
        if found:
            return value
        found, value = self._pop_single_value_filter(field, 'ne')
        if found:
            return not value
        return None

    def popStringFilter(self, field: str) -> str | None:
        _, value = self._pop_single_value_filter(field, 'eq')
        return value

    def popIntegerFilter(self, field: str) -> int | None:
        found, value = self._pop_single_value_filter(field, 'eq')
        if not found:
            return None
        try:
            return int(value)
        except ValueError as e:
            raise ValueError(f"Filter value for {field} should be integer, but got: {value}") from e

    def removePagination(self) -> None:
        self.limit = self.offset = None

    def removeOrder(self) -> None:
        self.order = None

    def popField(self, field: str) -> bool:
        try:
            i = self.fields.index(field)  # type: ignore[union-attr]
        except ValueError:
            return False
        del self.fields[i]  # type: ignore[union-attr]
        return True

    def findColumn(self, query: Select[Any], field: bytes | str) -> Any:
        # will throw key error if field not in mapping
        mapped = self.fieldMapping[field]  # type: ignore[index]
        for col in query.inner_columns:
            if str(col) == mapped:
                return col
        raise KeyError(f"unable to find field {field!r} in query")

    def applyFilterToSQLQuery(self, query: Select[Any], f: Filter) -> Select[Any]:
        field = f.field
        col = self.findColumn(query, field)
        # as sqlalchemy is overriding python operators, we can just use the same
        # python code generated by the filter
        return query.where(f.getOperator(sqlMode=True)(col, f.values))

    def applyOrderToSQLQuery(self, query: Select[Any], o: str) -> Select[Any]:
        reverse = False
        if o.startswith('-'):
            reverse = True
            o = o[1:]
        col = self.findColumn(query, o)
        if reverse:
            col = col.desc()
        return query.order_by(col)

    def applyToSQLQuery(self, query: Select[Any]) -> tuple[Select[Any], Select[Any] | None]:
        filters = self.filters
        order = self.order
        unmatched_filters: list[Filter] = []
        unmatched_order: list[str] = []
        # apply the filters if the name of field is found in the model, and
        # db2data
        for f in filters:
            try:
                query = self.applyFilterToSQLQuery(query, f)
            except KeyError:
                # if filter is unmatched, we will do the filtering manually in
                # self.apply
                unmatched_filters.append(f)

        # apply order if necessary
        if order:
            for o in order:
                try:
                    query = self.applyOrderToSQLQuery(query, o)
                except KeyError:
                    # if order is unmatched, we will do the ordering manually
                    # in self.apply
                    unmatched_order.append(o)

        # we cannot limit in sql if there is missing filtering or ordering
        if unmatched_filters or unmatched_order:
            if self.offset is not None or self.limit is not None:
                log.msg(
                    "Warning: limited data api query is not backed by db "
                    "because of following filters",
                    unmatched_filters,
                    unmatched_order,
                )
            self.filters = unmatched_filters
            self.order = tuple(unmatched_order)
            return query, None
        count_query = sa.select(sa.func.count()).select_from(query.alias('query'))
        self.order = None
        self.filters = []
        # finally, slice out the limit/offset
        if self.offset is not None:
            query = query.offset(self.offset)
            self.offset = None

        if self.limit is not None:
            query = query.limit(self.limit)
            self.limit = None

        return query, count_query

    def thd_execute(
        self, conn: Connection, q: Select[Any], dictFromRow: Callable[..., Any]
    ) -> list[Any] | base.ListResult:
        offset = self.offset
        limit = self.limit
        q, qc = self.applyToSQLQuery(q)
        res = conn.execute(q)
        rv: list[Any] | base.ListResult = [dictFromRow(row) for row in res.fetchall()]

        if qc is not None and (offset or limit):
            total = conn.execute(qc).scalar()
            rv = base.ListResult(rv)
            rv.offset = offset
            rv.total = total
            rv.limit = limit
        return rv

    def apply(self, data: Any) -> Any:
        if data is None:
            return data

        if self.fields:
            fields = set(self.fields)

            def includeFields(d: Any) -> Any:
                if isinstance(d, dict):
                    return dict((k, v) for k, v in d.items() if k in fields)
                elif dataclasses.is_dataclass(d):
                    raise TypeError("includeFields can't filter fields of dataclasses")
                raise NotSupportedFieldTypeError(d)

            applyFields: Callable[[Any], Any] | None = includeFields
        else:
            fields = None
            applyFields = None

        if isinstance(data, dict) or dataclasses.is_dataclass(data):
            # item details
            if fields:
                assert applyFields is not None
                data = applyFields(data)
            return data
        else:
            filters = self.filters
            order = self.order

            # item collection
            if isinstance(data, base.ListResult):
                # if pagination was applied, then fields, etc. must be empty
                assert not fields and not order and not filters, (
                    "endpoint must apply fields, order, and filters if it performs pagination"
                )
                offset = data.offset
                total = data.total
                limit = data.limit
            else:
                offset = None
                total = None
                limit = None

            if fields:
                assert applyFields is not None
                data = (applyFields(d) for d in data)

            # link the filters together and then flatten to list
            for f in self.filters:
                data = f.apply(data)
            data = list(data)

            if total is None:
                total = len(data)

            if self.order:
                _sort_order = self.order

                def keyFunc(elem: Any) -> list[NoneComparator | ReverseComparator]:
                    """
                    Do a multi-level sort by passing in the keys
                    to sort by.

                    @param elem: each item in the list to sort.
                    @return: a key used by sorted(). This will be a
                             list such as:
                             [a['lastName', a['firstName'], a['age']]
                    """
                    compareKey: list[NoneComparator | ReverseComparator] = []
                    for k in _sort_order:
                        doReverse = False
                        if k[0] == '-':
                            # If we get a key '-lastName',
                            # it means sort by 'lastName' in reverse.
                            k = k[1:]
                            doReverse = True
                        none_val = NoneComparator(_data_getter(elem, k))
                        entry: NoneComparator | ReverseComparator
                        if doReverse:
                            entry = ReverseComparator(none_val)
                        else:
                            entry = none_val
                        compareKey.append(entry)
                    return compareKey

                data.sort(key=keyFunc)

            # finally, slice out the limit/offset
            if self.offset is not None or self.limit is not None:
                if offset is not None or limit is not None:
                    raise AssertionError("endpoint must clear offset/limit")
                end = (self.offset or 0) + self.limit if self.limit is not None else None
                data = data[self.offset : end]
                offset = self.offset
                limit = self.limit

            rv = base.ListResult(data)
            rv.offset = offset
            rv.total = total
            rv.limit = limit
            return rv


# a resultSpec which does not implement filtering in python (for tests)
class OptimisedResultSpec(ResultSpec):
    def apply(self, data: Any) -> Any:
        return data

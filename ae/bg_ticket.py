#!/usr/bin/env python3
"""Byte-preserving parser/serializer for Esko Automation Engine BG tickets.

The format implemented here was recovered from the AE 22.11 Java classes
``BG_TInputStream``/``BG_TOutputStream`` and ``AT_TTicket`` and was checked
against the live read-only ticket store.  Parsed values retain Java numeric
widths, BG_TAny type identifiers, map/vector order, UTF-16 code-unit counts,
and date widths, so ``serialize(parse(data)) == data`` for supported BG data.

Only the Python standard library is required.  This module never writes to the
AE ticket store; callers explicitly choose an output path.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import gzip
import io
import os
import struct
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Optional, Sequence


# BG object tags (com.barco.bg.core.server.bgtypes.BG_TBGTypes).
TAG_NULL = 0x00
TAG_INT8 = 0x01
TAG_INT16 = 0x02
TAG_INT32 = 0x03
TAG_INT64 = 0x04
TAG_UINT8 = 0x05
TAG_UINT16 = 0x06
TAG_UINT32 = 0x07
TAG_UINT64 = 0x08
TAG_BOOL = 0x09
TAG_CHAR = 0x0A
TAG_FLOAT = 0x0B
TAG_DOUBLE = 0x0C
TAG_PACKABLE = 0x0D
TAG_SUPERCLASS = 0x0E
TAG_RAW = 0x0F
TAG_ANY = 0x40
TAG_STRING = 0x41
TAG_FILE_INFO = 0x42
TAG_URL = 0x43
TAG_USER_INFO = 0x44
TAG_DICT = 0x45
TAG_ARRAY = 0x46
TAG_LIST = 0x47
TAG_DATE = 0x48
TAG_TREE = 0x49
END_OF_PACKABLE = 0xFF

# BG_TAny type IDs.  ID 18 is also used for String, Map, Vector, Date, and
# arbitrary BG_IPackable values.
ANY_ILLEGAL = 0
ANY_NULL = 1
ANY_INT8 = 2
ANY_INT16 = 3
ANY_INT32 = 4
ANY_INT64 = 5
ANY_UINT8 = 6
ANY_UINT16 = 7
ANY_UINT32 = 8
ANY_UINT64 = 9
ANY_BOOL = 10
ANY_CHAR = 11
ANY_FLOAT = 12
ANY_DOUBLE = 13
ANY_IPACKABLE = 18

ANY_NAMES = {
    ANY_ILLEGAL: "Illegal",
    ANY_NULL: "Null",
    ANY_INT8: "Int8",
    ANY_INT16: "Int16",
    ANY_INT32: "Int32",
    ANY_INT64: "Int64",
    ANY_UINT8: "UInt8",
    ANY_UINT16: "UInt16",
    ANY_UINT32: "UInt32",
    ANY_UINT64: "UInt64",
    ANY_BOOL: "Bool",
    ANY_CHAR: "Char",
    ANY_FLOAT: "Float",
    ANY_DOUBLE: "Double",
    ANY_IPACKABLE: "IPackable/Complex",
}


class BGFormatError(ValueError):
    """Raised when a byte sequence is not valid BG data."""


@dataclass
class BGDate:
    seconds: int
    fraction_microseconds: int = 0
    seconds_width: int = 4

    @property
    def milliseconds(self) -> int:
        return self.seconds * 1000 + self.fraction_microseconds // 1000

    def as_datetime(self) -> _dt.datetime:
        return _dt.datetime.fromtimestamp(self.seconds, tz=_dt.timezone.utc) + _dt.timedelta(
            microseconds=self.fraction_microseconds
        )


@dataclass
class BGURL:
    protocol: "BGValue"
    user: "BGValue"
    password: "BGValue"
    host: "BGValue"
    port: "BGValue"
    path: "BGValue"
    params: "BGValue"


@dataclass
class BGUserInfo:
    user_id: "BGValue"
    domain: "BGValue"
    full_name: "BGValue"
    description: "BGValue"


@dataclass
class BGFileInfo:
    file_type: "BGValue"
    url: "BGValue"
    owner: "BGValue"
    size: "BGValue"
    access_time: "BGValue"
    modification_time: "BGValue"
    creation_time: "BGValue"
    file_type_name: "BGValue"


@dataclass
class BGDataBlock:
    declared_size: int
    payload_length: int
    data: bytes


@dataclass
class BGAny:
    type_id: int
    value: Optional["BGValue"] = None


@dataclass
class BGPackable:
    class_name: str
    fields: list["BGValue"] = field(default_factory=list)


@dataclass
class BGSuperclass:
    class_name: str
    fields: list["BGValue"] = field(default_factory=list)


@dataclass
class BGValue:
    kind: str
    value: Any = None
    # Byte span in the source buffer.  These are diagnostics only and do not
    # affect serialization.
    offset: Optional[int] = field(default=None, compare=False)
    end: Optional[int] = field(default=None, compare=False)

    def __repr__(self) -> str:
        return f"BGValue({self.kind!r}, {self.value!r})"


@dataclass
class Ticket:
    packable: BGPackable

    @property
    def ticket_info(self) -> BGValue:
        return self.packable.fields[0]

    @property
    def task_info(self) -> BGValue:
        return self.packable.fields[1]

    @property
    def inputs(self) -> BGValue:
        return self.packable.fields[2]

    @property
    def outputs(self) -> BGValue:
        return self.packable.fields[3]

    @property
    def parameters(self) -> BGValue:
        return self.packable.fields[4]

    @property
    def results(self) -> BGValue:
        return self.packable.fields[5]

    def section(self, name: str) -> BGValue:
        return {
            "TICKET": self.ticket_info,
            "TASK": self.task_info,
            "INPUTS": self.inputs,
            "OUTPUTS": self.outputs,
            "PARAMETERS": self.parameters,
            "RESULTS": self.results,
        }[name.upper()]


class BGParser:
    """Streaming parser for a single BG object."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def _need(self, count: int) -> None:
        if count < 0 or self.pos + count > len(self.data):
            raise BGFormatError(
                f"need {count} byte(s) at offset 0x{self.pos:x}, only "
                f"{len(self.data) - self.pos} remain"
            )

    def _u8(self) -> int:
        self._need(1)
        value = self.data[self.pos]
        self.pos += 1
        return value

    def _bytes(self, count: int) -> bytes:
        self._need(count)
        value = self.data[self.pos : self.pos + count]
        self.pos += count
        return value

    def _be(self, fmt: str, count: int) -> int:
        self._need(count)
        value = struct.unpack_from(fmt, self.data, self.pos)[0]
        self.pos += count
        return value

    def _fast_uint32(self) -> int:
        # BG_TUInt32.BG_PackFast writes its own type tag (7), followed by a
        # four-byte big-endian value.
        tag = self._u8()
        if tag != TAG_UINT32:
            raise BGFormatError(
                f"BG UInt32 tag is 0x{tag:02x}, expected 0x07 at 0x{self.pos - 1:x}"
            )
        return self._be(">I", 4)

    def parse_object(self) -> BGValue:
        start = self.pos
        tag = self._u8()
        value: BGValue
        if tag == TAG_NULL:
            value = BGValue("null", None)
        elif tag == TAG_INT8:
            value = BGValue("int8", self._be(">b", 1))
        elif tag == TAG_INT16:
            value = BGValue("int16", self._be(">h", 2))
        elif tag == TAG_INT32:
            value = BGValue("int32", self._be(">i", 4))
        elif tag == TAG_INT64:
            value = BGValue("int64", self._be(">q", 8))
        elif tag == TAG_UINT8:
            value = BGValue("uint8", self._be(">B", 1))
        elif tag == TAG_UINT16:
            value = BGValue("uint16", self._be(">H", 2))
        elif tag == TAG_UINT32:
            value = BGValue("uint32", self._be(">I", 4))
        elif tag == TAG_UINT64:
            value = BGValue("uint64", self._be(">Q", 8))
        elif tag == TAG_BOOL:
            value = BGValue("bool", bool(self._u8()))
        elif tag == TAG_CHAR:
            value = BGValue("char", self._u8())
        elif tag == TAG_FLOAT:
            value = BGValue("float", self._be(">f", 4))
        elif tag == TAG_DOUBLE:
            value = BGValue("double", self._be(">d", 8))
        elif tag == TAG_STRING:
            value = self._parse_string_body()
        elif tag == TAG_FILE_INFO:
            value = self._parse_file_info_body()
        elif tag == TAG_URL:
            value = self._parse_url_body()
        elif tag == TAG_USER_INFO:
            value = self._parse_user_info_body()
        elif tag == TAG_DICT:
            value = self._parse_dict_body()
        elif tag == TAG_ARRAY:
            value = self._parse_array_body()
        elif tag == TAG_LIST:
            value = self._parse_list_body()
        elif tag == TAG_DATE:
            value = self._parse_date_body()
        elif tag == TAG_TREE:
            value = self._parse_tree_body()
        elif tag == TAG_ANY:
            value = self._parse_any_body()
        elif tag == TAG_PACKABLE:
            value = self._parse_packable_body()
        elif tag == TAG_SUPERCLASS:
            value = self._parse_superclass_body()
        elif tag == TAG_RAW:
            raise BGFormatError(f"standalone raw tag 0x0f at offset 0x{start:x}")
        else:
            raise BGFormatError(
                f"unknown BG object tag 0x{tag:02x} at offset 0x{start:x}"
            )
        value.offset = start
        value.end = self.pos
        return value

    def parse_any_value(self) -> BGValue:
        """Read a map/vector/tree value, which is normally BG_TAny-framed."""
        return self.parse_object()

    def _parse_string_body(self) -> BGValue:
        char_count = self._fast_uint32()
        raw_tag = self._u8()
        if raw_tag != TAG_RAW:
            raise BGFormatError(
                f"BG string raw tag is 0x{raw_tag:02x}, expected 0x0f at 0x{self.pos - 1:x}"
            )
        byte_count = self._be(">I", 4)
        raw = self._bytes(byte_count)
        if byte_count != char_count * 2:
            raise BGFormatError(
                f"BG string has {char_count} UTF-16 units but {byte_count} bytes at 0x{self.pos - byte_count:x}"
            )
        text = raw.decode("utf-16-be", errors="surrogatepass")
        return BGValue("string", text)

    def _parse_any_body(self) -> BGValue:
        prefix_tag = self._u8()
        if prefix_tag != TAG_UINT8:
            raise BGFormatError(
                f"BG_TAny prefix tag is 0x{prefix_tag:02x}, expected 0x05 at 0x{self.pos - 1:x}"
            )
        type_id = self._u8()
        if type_id in (ANY_ILLEGAL, ANY_NULL):
            return BGValue("any", BGAny(type_id, None))
        return BGValue("any", BGAny(type_id, self.parse_object()))

    def _parse_dict_body(self) -> BGValue:
        count = self._fast_uint32()
        entries: list[tuple[BGValue, BGValue]] = []
        for _ in range(count):
            key = self.parse_object()
            value = self.parse_any_value()
            entries.append((key, value))
        return BGValue("dict", entries)

    def _parse_array_body(self) -> BGValue:
        if self._u8() != TAG_INT32:
            raise BGFormatError(f"BG vector lower bound is not Int32 at 0x{self.pos - 1:x}")
        null_count = self._be(">i", 4)
        if self._u8() != TAG_INT32:
            raise BGFormatError(f"BG vector size is not Int32 at 0x{self.pos - 1:x}")
        size = self._be(">i", 4)
        if null_count < 0 or size < 0 or size < null_count:
            raise BGFormatError(f"invalid BG vector bounds nulls={null_count}, size={size}")
        if self._u8() != TAG_BOOL:
            raise BGFormatError(f"BG vector capacity flag is not Bool at 0x{self.pos - 1:x}")
        capacity_growth = bool(self._u8())
        if self._u8() != TAG_BOOL:
            raise BGFormatError(f"BG vector shrink flag is not Bool at 0x{self.pos - 1:x}")
        shrink_growth = bool(self._u8())
        items = [self.parse_any_value() for _ in range(size - null_count)]
        return BGValue(
            "array",
            {
                "null_count": null_count,
                "size": size,
                "capacity_growth": capacity_growth,
                "shrink_growth": shrink_growth,
                "items": items,
            },
        )

    def _parse_list_body(self) -> BGValue:
        count = self._fast_uint32()
        items = [self.parse_any_value() for _ in range(count)]
        return BGValue("list", items)

    def _parse_date_body(self) -> BGValue:
        sec_tag = self._u8()
        if sec_tag == TAG_UINT32:
            seconds = self._be(">I", 4)
            width = 4
        elif sec_tag == TAG_UINT64:
            seconds = self._be(">Q", 8)
            width = 8
        else:
            raise BGFormatError(f"BG date seconds tag is 0x{sec_tag:02x} at 0x{self.pos - 1:x}")
        if self._u8() != TAG_UINT32:
            raise BGFormatError(f"BG date fraction is not UInt32 at 0x{self.pos - 1:x}")
        fraction = self._be(">I", 4)
        return BGValue("date", BGDate(seconds, fraction, width))

    def _parse_url_body(self) -> BGValue:
        protocol = self.parse_object()
        user = self.parse_object()
        password = self.parse_object()
        host = self.parse_object()
        port = self.parse_object()
        path = self.parse_object()
        params = self.parse_object()
        return BGValue("url", BGURL(protocol, user, password, host, port, path, params))

    def _parse_user_info_body(self) -> BGValue:
        return BGValue(
            "user_info",
            BGUserInfo(
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
            ),
        )

    def _parse_file_info_body(self) -> BGValue:
        return BGValue(
            "file_info",
            BGFileInfo(
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
                self.parse_object(),
            ),
        )

    def _parse_tree_body(self) -> BGValue:
        count = self._fast_uint32()
        entries: list[tuple[BGValue, BGValue]] = []
        for _ in range(count):
            key = self.parse_object()
            # Non-leaf children are written directly as BG_TTree objects;
            # leaf data is BG_TAny-framed.
            if self.data[self.pos] == TAG_TREE:
                value = self.parse_object()
            else:
                value = self.parse_any_value()
            entries.append((key, value))
        return BGValue("tree", entries)

    def _parse_packable_body(self) -> BGValue:
        class_len = self._be(">I", 4)
        class_name = self._bytes(class_len).decode("ascii")
        if class_name == "BG_TDataBlock":
            declared = self._fast_uint32()
            payload_length = 0
            payload = b""
            if declared > 0:
                if self._u8() != TAG_RAW:
                    raise BGFormatError(
                        f"BG_TDataBlock raw tag is invalid at 0x{self.pos - 1:x}"
                    )
                payload_length = self._be(">I", 4)
                payload = self._bytes(payload_length)
            if self._u8() != END_OF_PACKABLE:
                raise BGFormatError(f"BG_TDataBlock trailer missing at 0x{self.pos - 1:x}")
            return BGValue(
                "data_block",
                BGDataBlock(declared, payload_length, payload),
            )

        fields: list[BGValue] = []
        if class_name == "AT_TTicket":
            fields = [self.parse_object() for _ in range(6)]
            if self._u8() != END_OF_PACKABLE:
                raise BGFormatError(f"AT_TTicket trailer missing at 0x{self.pos - 1:x}")
            return BGValue("packable", BGPackable(class_name, fields))

        if class_name == "AT_TInfo":
            version_value = self.parse_object()
            fields.append(version_value)
            version = int(version_value.value) if version_value.kind == "uint8" else 0
            if version >= 1:
                fields.append(self.parse_object())  # ID
            if version >= 2:
                fields.append(self.parse_object())  # TaskName
                fields.append(self.parse_object())  # Description
                fields.append(self.parse_object())  # Public
            if version >= 3:
                fields.append(self.parse_object())  # UserDescription
            if version >= 4:
                fields.append(self.parse_object())  # Tags
            if version >= 5:
                fields.append(self.parse_object())  # CreationTime (BG_TAny)
                fields.append(self.parse_object())  # UserName (BG_TAny)
            if version >= 6:
                fields.append(self.parse_object())  # CloudAttributes (BG_TAny)
            if version >= 7:
                fields.append(self.parse_object())  # Locked
            if version >= 8:
                fields.append(self.parse_object())  # LockedBy (BG_TAny)
            if self._u8() != END_OF_PACKABLE:
                raise BGFormatError(f"AT_TInfo trailer missing at 0x{self.pos - 1:x}")
            return BGValue("packable", BGPackable(class_name, fields))

        # Generic BG_IPackable bodies are a sequence of BG objects followed by
        # the 0xff trailer emitted by BG_TOutputStream.WritePackable.
        while True:
            if self.pos >= len(self.data):
                raise BGFormatError(f"{class_name} packable has no trailer")
            if self.data[self.pos] == END_OF_PACKABLE:
                self.pos += 1
                break
            fields.append(self.parse_object())
        return BGValue("packable", BGPackable(class_name, fields))

    def _parse_superclass_body(self) -> BGValue:
        class_len = self._be(">I", 4)
        class_name = self._bytes(class_len).decode("ascii")
        fields: list[BGValue] = []
        while True:
            if self.pos >= len(self.data):
                raise BGFormatError(f"superclass {class_name} has no trailer")
            if self.data[self.pos] == END_OF_PACKABLE:
                self.pos += 1
                break
            fields.append(self.parse_object())
        return BGValue("superclass", BGSuperclass(class_name, fields))


class BGWriter:
    """Serializer for parsed BG values."""

    def __init__(self):
        self.out = io.BytesIO()

    def bytes(self) -> bytes:
        return self.out.getvalue()

    def _bytes(self, data: bytes) -> None:
        self.out.write(data)

    def _u8(self, value: int) -> None:
        self.out.write(bytes((value & 0xFF,)))

    def _be(self, fmt: str, value: int) -> None:
        self.out.write(struct.pack(fmt, value))

    def _fast_uint32(self, value: int) -> None:
        if not 0 <= value <= 0xFFFFFFFF:
            raise ValueError(f"UInt32 out of range: {value}")
        self._u8(TAG_UINT32)
        self._be(">I", value)

    def write_object(self, value: BGValue) -> None:
        kind = value.kind
        if kind == "null":
            self._u8(TAG_NULL)
        elif kind == "int8":
            self._u8(TAG_INT8)
            self._be(">b", int(value.value))
        elif kind == "int16":
            self._u8(TAG_INT16)
            self._be(">h", int(value.value))
        elif kind == "int32":
            self._u8(TAG_INT32)
            self._be(">i", int(value.value))
        elif kind == "int64":
            self._u8(TAG_INT64)
            self._be(">q", int(value.value))
        elif kind == "uint8":
            self._u8(TAG_UINT8)
            self._be(">B", int(value.value))
        elif kind == "uint16":
            self._u8(TAG_UINT16)
            self._be(">H", int(value.value))
        elif kind == "uint32":
            self._u8(TAG_UINT32)
            self._be(">I", int(value.value))
        elif kind == "uint64":
            self._u8(TAG_UINT64)
            self._be(">Q", int(value.value))
        elif kind == "bool":
            self._u8(TAG_BOOL)
            self._u8(1 if value.value else 0)
        elif kind == "char":
            self._u8(TAG_CHAR)
            self._u8(int(value.value))
        elif kind == "float":
            self._u8(TAG_FLOAT)
            self._be(">f", float(value.value))
        elif kind == "double":
            self._u8(TAG_DOUBLE)
            self._be(">d", float(value.value))
        elif kind == "string":
            self._write_string(str(value.value))
        elif kind == "file_info":
            self._u8(TAG_FILE_INFO)
            info: BGFileInfo = value.value
            for item in (
                info.file_type,
                info.url,
                info.owner,
                info.size,
                info.access_time,
                info.modification_time,
                info.creation_time,
                info.file_type_name,
            ):
                self.write_object(item)
        elif kind == "url":
            self._u8(TAG_URL)
            url: BGURL = value.value
            for item in (
                url.protocol,
                url.user,
                url.password,
                url.host,
                url.port,
                url.path,
                url.params,
            ):
                self.write_object(item)
        elif kind == "user_info":
            self._u8(TAG_USER_INFO)
            user: BGUserInfo = value.value
            for item in (user.user_id, user.domain, user.full_name, user.description):
                self.write_object(item)
        elif kind == "dict":
            self._u8(TAG_DICT)
            entries: list[tuple[BGValue, BGValue]] = value.value
            self._fast_uint32(len(entries))
            for key, item in entries:
                self.write_object(key)
                self.write_any_value(item)
        elif kind == "array":
            self._u8(TAG_ARRAY)
            array: dict[str, Any] = value.value
            null_count = int(array["null_count"])
            size = int(array["size"])
            items: list[BGValue] = list(array["items"])
            if size - null_count != len(items):
                raise ValueError("BG array item count does not match bounds")
            self._u8(TAG_INT32)
            self._be(">i", null_count)
            self._u8(TAG_INT32)
            self._be(">i", size)
            self._u8(TAG_BOOL)
            self._u8(1 if array["capacity_growth"] else 0)
            self._u8(TAG_BOOL)
            self._u8(1 if array["shrink_growth"] else 0)
            for item in items:
                self.write_any_value(item)
        elif kind == "list":
            self._u8(TAG_LIST)
            items = list(value.value)
            self._fast_uint32(len(items))
            for item in items:
                self.write_any_value(item)
        elif kind == "date":
            self._u8(TAG_DATE)
            date: BGDate = value.value
            if date.seconds_width == 8:
                self._u8(TAG_UINT64)
                self._be(">Q", date.seconds)
            else:
                if not 0 <= date.seconds <= 0xFFFFFFFF:
                    raise ValueError("date seconds require seconds_width=8")
                self._u8(TAG_UINT32)
                self._be(">I", date.seconds)
            self._fast_uint32(date.fraction_microseconds)
        elif kind == "tree":
            self._u8(TAG_TREE)
            entries = list(value.value)
            self._fast_uint32(len(entries))
            for key, item in entries:
                self.write_object(key)
                if item.kind == "tree":
                    self.write_object(item)
                else:
                    self.write_any_value(item)
        elif kind == "any":
            self._write_any_body(value.value)
        elif kind == "packable":
            self._write_packable_body(value.value)
        elif kind == "superclass":
            self._write_superclass_body(value.value)
        elif kind == "data_block":
            self._write_data_block_body(value.value)
        else:
            raise ValueError(f"cannot serialize BG kind {kind!r}")

    def _write_string(self, text: str) -> None:
        raw = text.encode("utf-16-be", errors="surrogatepass")
        char_count = len(raw) // 2
        self._u8(TAG_STRING)
        self._fast_uint32(char_count)
        self._u8(TAG_RAW)
        self._be(">I", len(raw))
        self._bytes(raw)

    def _write_any_body(self, any_value: BGAny) -> None:
        self._u8(TAG_ANY)
        self._u8(TAG_UINT8)
        self._u8(any_value.type_id)
        if any_value.type_id not in (ANY_ILLEGAL, ANY_NULL):
            if any_value.value is None:
                raise ValueError(f"BG_TAny type {any_value.type_id} has no value")
            self.write_object(any_value.value)

    def write_any_value(self, value: BGValue) -> None:
        if value.kind == "any":
            self.write_object(value)
        else:
            self._write_any_body(BGAny(infer_any_type(value), value))

    def _write_packable_header(self, class_name: str) -> None:
        raw_name = class_name.encode("ascii")
        self._u8(TAG_PACKABLE)
        self._be(">I", len(raw_name))
        self._bytes(raw_name)

    def _write_packable_body(self, packable: BGPackable) -> None:
        self._write_packable_header(packable.class_name)
        if packable.class_name == "AT_TTicket" and len(packable.fields) != 6:
            raise ValueError("AT_TTicket must have six sections")
        if packable.class_name == "AT_TInfo" and not packable.fields:
            raise ValueError("AT_TInfo must contain a version")
        for item in packable.fields:
            self.write_object(item)
        self._u8(END_OF_PACKABLE)

    def _write_data_block_body(self, block: BGDataBlock) -> None:
        self._write_packable_header("BG_TDataBlock")
        self._fast_uint32(block.declared_size)
        if block.declared_size > 0:
            self._u8(TAG_RAW)
            self._be(">I", block.payload_length)
            self._bytes(block.data)
        self._u8(END_OF_PACKABLE)

    def _write_superclass_body(self, superclass: BGSuperclass) -> None:
        raw_name = superclass.class_name.encode("ascii")
        self._u8(TAG_SUPERCLASS)
        self._be(">I", len(raw_name))
        self._bytes(raw_name)
        for item in superclass.fields:
            self.write_object(item)
        self._u8(END_OF_PACKABLE)


def infer_any_type(value: BGValue) -> int:
    mapping = {
        "int8": ANY_INT8,
        "int16": ANY_INT16,
        "int32": ANY_INT32,
        "int64": ANY_INT64,
        "uint8": ANY_UINT8,
        "uint16": ANY_UINT16,
        "uint32": ANY_UINT32,
        "uint64": ANY_UINT64,
        "bool": ANY_BOOL,
        "char": ANY_CHAR,
        "float": ANY_FLOAT,
        "double": ANY_DOUBLE,
        "string": ANY_IPACKABLE,
        "date": ANY_IPACKABLE,
        "url": ANY_IPACKABLE,
        "user_info": ANY_IPACKABLE,
        "file_info": ANY_IPACKABLE,
        "dict": ANY_IPACKABLE,
        "array": ANY_IPACKABLE,
        "list": ANY_IPACKABLE,
        "tree": ANY_IPACKABLE,
        "packable": ANY_IPACKABLE,
        "superclass": ANY_IPACKABLE,
        "data_block": ANY_IPACKABLE,
        "null": ANY_ILLEGAL,
    }
    try:
        return mapping[value.kind]
    except KeyError as exc:
        raise ValueError(f"cannot infer BG_TAny type for {value.kind!r}") from exc


def parse_object(data: bytes) -> BGValue:
    parser = BGParser(data)
    value = parser.parse_object()
    if parser.pos != len(data):
        raise BGFormatError(
            f"{len(data) - parser.pos} trailing byte(s) after BG object at 0x{parser.pos:x}"
        )
    return value


def serialize_object(value: BGValue) -> bytes:
    writer = BGWriter()
    writer.write_object(value)
    return writer.bytes()


def parse_ticket(data: bytes) -> Ticket:
    parser = BGParser(data)
    value = parser.parse_object()
    if parser.pos != len(data):
        raise BGFormatError(
            f"{len(data) - parser.pos} trailing byte(s) after ticket at 0x{parser.pos:x}"
        )
    if value.kind != "packable" or value.value.class_name != "AT_TTicket":
        actual = value.value.class_name if value.kind == "packable" else value.kind
        raise BGFormatError(f"expected AT_TTicket, found {actual}")
    return Ticket(value.value)


def serialize_ticket(ticket: Ticket | BGPackable) -> bytes:
    packable = ticket.packable if isinstance(ticket, Ticket) else ticket
    writer = BGWriter()
    writer.write_object(BGValue("packable", packable))
    return writer.bytes()


def unwrap_any(value: BGValue | None) -> BGValue | None:
    if value is not None and value.kind == "any":
        return value.value.value
    return value


def map_get(value: BGValue, key: str, default: Any = None) -> Any:
    if value.kind != "dict":
        raise TypeError("BGValue is not a dictionary")
    for entry_key, entry_value in value.value:
        unwrapped_key = unwrap_any(entry_key)
        if unwrapped_key is not None and unwrapped_key.kind == "string":
            if unwrapped_key.value == key:
                unwrapped = unwrap_any(entry_value)
                return unwrapped.value if unwrapped is not None else default
    return default


def map_get_node(value: BGValue, key: str) -> Optional[BGValue]:
    if value.kind != "dict":
        raise TypeError("BGValue is not a dictionary")
    for entry_key, entry_value in value.value:
        unwrapped_key = unwrap_any(entry_key)
        if unwrapped_key is not None and unwrapped_key.kind == "string":
            if unwrapped_key.value == key:
                return unwrap_any(entry_value)
    return None


def map_set(value: BGValue, key: str, new_value: BGValue) -> None:
    if value.kind != "dict":
        raise TypeError("BGValue is not a dictionary")
    key_node = BGValue("string", key)
    for index, (entry_key, _) in enumerate(value.value):
        unwrapped_key = unwrap_any(entry_key)
        if unwrapped_key is not None and unwrapped_key.kind == "string" and unwrapped_key.value == key:
            value.value[index] = (entry_key, BGValue("any", BGAny(infer_any_type(new_value), new_value)))
            return
    value.value.append((key_node, BGValue("any", BGAny(infer_any_type(new_value), new_value))))


def _span(value: BGValue) -> str:
    if value.offset is None:
        return ""
    end = value.end if value.end is not None else value.offset
    return f" [0x{value.offset:04x}-0x{end:04x})"


def dump_value(value: BGValue, indent: int = 0, label: str = "") -> str:
    """Human-readable structural dump with source byte offsets."""
    prefix = " " * indent
    head = prefix + (label + " " if label else "") + f"{value.kind}{_span(value)}"
    kind = value.kind
    if kind == "string":
        return head + " = " + repr(value.value)
    if kind in {
        "null",
        "int8",
        "int16",
        "int32",
        "int64",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "bool",
        "char",
        "float",
        "double",
    }:
        return head + " = " + repr(value.value)
    if kind == "any":
        any_value: BGAny = value.value
        result = head + f" = BG_TAny(type={any_value.type_id}, {ANY_NAMES.get(any_value.type_id, 'Unknown')})"
        if any_value.value is not None:
            result += "\n" + dump_value(any_value.value, indent + 2)
        return result
    if kind == "date":
        date: BGDate = value.value
        return head + f" = {date.as_datetime().isoformat()} ({date.seconds_width}-byte seconds)"
    if kind == "dict":
        result = head + f" = BG_TDict({len(value.value)} entries)"
        for key, item in value.value:
            result += "\n" + dump_value(key, indent + 2, "KEY")
            result += "\n" + dump_value(item, indent + 2, "VALUE")
        return result
    if kind == "array":
        array: dict[str, Any] = value.value
        result = head + (
            f" = BG_TArray(size={array['size']}, nulls={array['null_count']}, "
            f"flags={array['capacity_growth']}/{array['shrink_growth']})"
        )
        for index, item in enumerate(array["items"]):
            result += "\n" + dump_value(item, indent + 2, f"[{index + array['null_count']}]")
        return result
    if kind == "list":
        result = head + f" = BG_TList({len(value.value)} items)"
        for index, item in enumerate(value.value):
            result += "\n" + dump_value(item, indent + 2, f"[{index}]")
        return result
    if kind == "tree":
        result = head + f" = BG_TTree({len(value.value)} entries)"
        for key, item in value.value:
            result += "\n" + dump_value(key, indent + 2, "KEY")
            result += "\n" + dump_value(item, indent + 2, "VALUE")
        return result
    if kind == "url":
        url: BGURL = value.value
        result = head + " = BG_TURL"
        for name, item in (
            ("protocol", url.protocol),
            ("user", url.user),
            ("password", url.password),
            ("host", url.host),
            ("port", url.port),
            ("path", url.path),
            ("params", url.params),
        ):
            result += "\n" + dump_value(item, indent + 2, name.upper())
        return result
    if kind == "user_info":
        user: BGUserInfo = value.value
        result = head + " = BG_TUserInfo"
        for name, item in (
            ("user_id", user.user_id),
            ("domain", user.domain),
            ("full_name", user.full_name),
            ("description", user.description),
        ):
            result += "\n" + dump_value(item, indent + 2, name.upper())
        return result
    if kind == "file_info":
        info: BGFileInfo = value.value
        result = head + " = BG_TFileInfo"
        for name, item in (
            ("type", info.file_type),
            ("url", info.url),
            ("owner", info.owner),
            ("size", info.size),
            ("access_time", info.access_time),
            ("modification_time", info.modification_time),
            ("creation_time", info.creation_time),
            ("file_type", info.file_type_name),
        ):
            result += "\n" + dump_value(item, indent + 2, name.upper())
        return result
    if kind == "data_block":
        block: BGDataBlock = value.value
        result = head + f" = BG_TDataBlock(declared={block.declared_size}, payload={block.payload_length})"
        if block.data.startswith(b"\x1f\x8b"):
            try:
                decompressed = gzip.decompress(block.data)
                result += f" gzip={len(decompressed)} bytes"
            except Exception:
                result += " gzip=invalid"
        return result
    if kind == "packable":
        packable: BGPackable = value.value
        result = head + f" = {packable.class_name}({len(packable.fields)} fields)"
        for index, item in enumerate(packable.fields):
            result += "\n" + dump_value(item, indent + 2, f"FIELD[{index}]")
        return result
    if kind == "superclass":
        superclass: BGSuperclass = value.value
        result = head + f" = SUPERCLASS {superclass.class_name}({len(superclass.fields)} fields)"
        for index, item in enumerate(superclass.fields):
            result += "\n" + dump_value(item, indent + 2, f"FIELD[{index}]")
        return result
    return head + f" = {value.value!r}"


def hexdump(data: bytes, width: int = 16) -> str:
    lines = []
    for offset in range(0, len(data), width):
        chunk = data[offset : offset + width]
        hex_part = " ".join(f"{byte:02x}" for byte in chunk)
        ascii_part = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in chunk)
        lines.append(f"{offset:08x}  {hex_part:<{width * 3 - 1}}  |{ascii_part}|")
    return "\n".join(lines)


def _read(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def _main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket", help="BG ticket file")
    parser.add_argument("-o", "--output", help="write reparsed bytes to this file")
    parser.add_argument("--dump", action="store_true", help="print hex and structural dump")
    parser.add_argument("--extract-gzip", help="extract gzip data blocks to this directory")
    args = parser.parse_args(argv)

    data = _read(args.ticket)
    ticket = parse_ticket(data)
    rebuilt = serialize_ticket(ticket)
    if rebuilt != data:
        raise SystemExit("ERROR: byte round-trip mismatch")
    print(f"OK: {args.ticket}: {len(data)} bytes; byte-perfect round trip")
    if args.output:
        with open(args.output, "wb") as handle:
            handle.write(rebuilt)
    if args.dump:
        print("\n=== HEX DUMP ===")
        print(hexdump(data))
        print("\n=== STRUCTURAL DUMP ===")
        print(dump_value(BGValue("packable", ticket.packable, 0, len(data))))
    if args.extract_gzip:
        os.makedirs(args.extract_gzip, exist_ok=True)
        count = 0
        for block in iter_data_blocks(BGValue("packable", ticket.packable)):
            if not block.data.startswith(b"\x1f\x8b"):
                continue
            count += 1
            target = os.path.join(args.extract_gzip, f"data_block_{count:03d}.bin")
            with open(target, "wb") as handle:
                handle.write(block.data)
            print(f"wrote {target}")
    return 0


def iter_data_blocks(value: BGValue) -> Iterator[BGDataBlock]:
    if value.kind == "data_block":
        yield value.value
    elif value.kind == "any" and value.value.value is not None:
        yield from iter_data_blocks(value.value.value)
    elif value.kind in ("dict", "tree"):
        for key, item in value.value:
            yield from iter_data_blocks(item)
    elif value.kind == "array":
        for item in value.value["items"]:
            yield from iter_data_blocks(item)
    elif value.kind == "list":
        for item in value.value:
            yield from iter_data_blocks(item)
    elif value.kind == "packable":
        for item in value.value.fields:
            yield from iter_data_blocks(item)


if __name__ == "__main__":
    raise SystemExit(_main())

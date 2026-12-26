"""OS1 response types. Positions use pixels in the original frame."""

from typing import Literal, TypedDict, Union, get_args

ActionName = Literal[
    "click",
    "double_click",
    "right_click",
    "move",
    "drag",
    "scroll",
    "type",
    "key",
    "hotkey",
    "tap",
    "swipe",
    "long_press",
    "point",
    "draw",
    "describe",
    "ask",
    "confirm",
]
ACTIONS: tuple[ActionName, ...] = get_args(ActionName)
Frame = Union[bytes, bytearray, memoryview, str]
Status = Literal["executed", "skipped", "failed", "denied", "answered"]


class Position(TypedDict):
    x: int
    y: int


class Click(Position):
    type: Literal["click", "double_click", "right_click", "move", "tap"]


class Press(Position):
    type: Literal["long_press"]
    duration_ms: int


class Scroll(Position):
    type: Literal["scroll"]
    delta_x: int
    delta_y: int


Motion = TypedDict(
    "Motion",
    {
        "type": Literal["drag", "swipe"],
        "from": list[int],
        "to": list[int],
        "duration_ms": int,
    },
)


class TypeText(TypedDict):
    type: Literal["type"]
    text: str


class Key(TypedDict):
    type: Literal["key"]
    key: str


class Hotkey(TypedDict):
    type: Literal["hotkey"]
    keys: list[str]


Physical = Union[Click, Press, Scroll, Motion, TypeText, Key, Hotkey]


class Point(Position):
    type: Literal["point"]


class Circle(TypedDict):
    type: Literal["draw"]
    shape: Literal["circle"]
    center: list[int]
    radius: int


Line = TypedDict(
    "Line",
    {
        "type": Literal["draw"],
        "shape": Literal["arrow", "underline"],
        "from": list[int],
        "to": list[int],
    },
)


class Highlight(TypedDict):
    type: Literal["draw"]
    shape: Literal["highlight"]
    bounds: list[int]


class Confirm(TypedDict):
    type: Literal["confirm"]
    message: str
    pending_action: Physical


class Ask(TypedDict):
    type: Literal["ask"]
    message: str


class Describe(TypedDict):
    type: Literal["describe"]
    text: str


class State(TypedDict):
    type: Literal["wait", "done", "blocked"]


Action = Union[Physical, Point, Circle, Line, Highlight, Confirm, Ask, Describe, State]


class AudioFormat(TypedDict):
    format: Literal["pcm_s16le"]
    sample_rate: Literal[16000]
    channels: Literal[1]


class Spoken(AudioFormat):
    status: Literal["complete"]
    audio: str


class Streaming(AudioFormat):
    status: Literal["streaming"]


class Unavailable(TypedDict):
    status: Literal["unavailable"]


class _OptionalFields(TypedDict, total=False):
    frame_id: str
    speech: Union[Spoken, Streaming, Unavailable]


class Prediction(_OptionalFields):
    id: str
    width: int
    height: int
    action: Action


class AudioState(TypedDict):
    type: Literal["session.updated"]
    audio_input: bool
    audio_output: bool


class Waypoint(Position):
    at_ms: int

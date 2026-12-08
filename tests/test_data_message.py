from datetime import datetime

import bdkpython as bdk
import pytest
from bitcoin_safe_lib.bitcoin_data.data import Data, DataType

from bitcoin_nostr_chat.chat_dm import ChatDM, ChatLabel


@pytest.mark.parametrize("use_compression", [True, False])
def test_label_message_wire_format_roundtrip(use_compression: bool) -> None:
    label = '{"type":"tx","ref":"abc","label":"example"}'
    message = ChatDM(
        label=ChatLabel.GroupChat,
        created_at=datetime.fromtimestamp(1700000000),
        description="label update",
        data=Data(label, DataType.LabelsBip329, bdk.Network.REGTEST),
        use_compression=use_compression,
    )

    assert message.dump()["data"] == {"data": label, "data_type": "LabelsBip329"}
    received = ChatDM.from_serialized(message.serialize(), network=bdk.Network.REGTEST)
    assert received.dump()["data"] == message.dump()["data"]
    assert received.data.data_type is DataType.LabelsBip329

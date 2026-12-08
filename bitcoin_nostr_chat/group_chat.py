#
# Nostr Sync
# Copyright (C) 2024 Andreas Griffin
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of version 3 of the GNU General Public License as
# published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see https://www.gnu.org/licenses/gpl-3.0.html
#
# The above copyright notice and this permission notice shall be
# included in all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
# EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
# MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
# BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
# ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
# CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
import logging
from abc import abstractmethod
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import cast

import bdkpython as bdk
from bitcoin_safe_lib.async_tools.loop_in_thread import LoopInThread
from bitcoin_safe_lib.bitcoin_data.data import DataType
from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from nostr_sdk import EventId, Keys, PublicKey
from PyQt6.QtCore import QObject, pyqtSignal

from bitcoin_nostr_chat import DEFAULT_USE_COMPRESSION
from bitcoin_nostr_chat.annoucement_dm import AccouncementDM
from bitcoin_nostr_chat.base_dm import BaseDM
from bitcoin_nostr_chat.chat_dm import ChatDM, ChatLabel
from bitcoin_nostr_chat.dm_connection import DmConnection
from bitcoin_nostr_chat.relay_list import RelayList
from bitcoin_nostr_chat.utils import filtered_for_init

logger = logging.getLogger(__name__)


class BaseProtocol(QObject):
    signal_dm = cast(SignalProtocol[[BaseDM]], pyqtSignal(BaseDM))

    def __init__(
        self,
        sync_start: datetime | None,
        network: bdk.Network,
        loop_in_thread: LoopInThread | None,
        keys: Keys | None = None,
        dm_connection_dump: dict | None = None,
        parent: QObject | None = None,
    ) -> None:
        "Either keys or dm_connection_dump must be given"
        super().__init__(parent=parent)
        # start_time saves the last shutdown time
        self.sync_start = sync_start
        self.network = network
        self.loop_in_thread = loop_in_thread

        if dm_connection_dump:
            self.dm_connection = DmConnection.from_dump(
                d=dm_connection_dump,
                signal_dm=self.signal_dm,
                from_serialized=self.from_serialized,
                get_currently_allowed=self.get_currently_allowed,
                network=network,
                loop_in_thread=self.loop_in_thread,
                parent=self,
            )
        elif keys:
            self.dm_connection = DmConnection(
                signal_dm=self.signal_dm,
                from_serialized=self.from_serialized,
                keys=keys,
                get_currently_allowed=self.get_currently_allowed,
                loop_in_thread=self.loop_in_thread,
                parent=self,
            )
        else:
            raise Exception("Either dm_connection_dump or keys must be specified")

    def my_public_key(self) -> PublicKey:
        return self.dm_connection.async_dm_connection.keys.public_key()

    @abstractmethod
    def subscribe(self, on_done: Callable[[str | None], None] | None = None):
        pass

    @abstractmethod
    def from_serialized(self, base85_encoded_data: str) -> BaseDM:
        pass

    def refresh_dm_connection(
        self,
        keys: Keys | None = None,
        relay_list: RelayList | None = None,
        sync_start: datetime | None = None,
        on_done: Callable[[str | None], None] | None = None,
    ):
        keys = keys if keys else self.dm_connection.async_dm_connection.keys
        relay_list = relay_list if relay_list else self.dm_connection.async_dm_connection.relay_list

        self.dm_connection.disconnect_clients()
        self.dm_connection.async_dm_connection.relay_list = relay_list
        # prevent redownloading the messages by setting the time to now
        self.sync_start = sync_start

        self.dm_connection.async_dm_connection.create_clients(
            keys, processed_dms=self.dm_connection.async_dm_connection.notification_handler.processed_dms
        )
        self.subscribe(on_done=on_done)

    def set_relay_list(
        self,
        relay_list: RelayList,
        on_done: Callable[[str | None], None] | None = None,
    ):
        self.refresh_dm_connection(relay_list=relay_list, sync_start=None, on_done=on_done)

    @abstractmethod
    def get_currently_allowed(self) -> set[str]:
        pass

    def close(self):
        self.dm_connection.close()


class NostrProtocol(BaseProtocol):
    signal_dm = cast(SignalProtocol[[AccouncementDM]], pyqtSignal(AccouncementDM))

    def __init__(
        self,
        network: bdk.Network,
        sync_start: datetime | None,
        loop_in_thread: LoopInThread | None,
        keys: Keys | None = None,
        dm_connection_dump: dict | None = None,
        use_compression=DEFAULT_USE_COMPRESSION,
        parent: QObject | None = None,
    ) -> None:
        "Either keys or dm_connection_dump must be given"
        super().__init__(
            keys=keys,
            dm_connection_dump=dm_connection_dump,
            sync_start=sync_start,
            parent=parent,
            network=network,
            loop_in_thread=loop_in_thread,
        )
        self.use_compression = use_compression

    def get_currently_allowed(self) -> set[str]:
        return set([self.my_public_key().to_bech32()])

    def from_serialized(self, base85_encoded_data: str) -> AccouncementDM:
        return AccouncementDM.from_serialized(base85_encoded_data=base85_encoded_data, network=self.network)

    def list_public_keys(self):
        pass

    def publish_public_key(self, author_public_key: PublicKey, force=False):
        logger.debug(f"starting publish_public_key {self.my_public_key().to_bech32()=}")
        if not force and self.dm_connection.async_dm_connection.public_key_was_published(author_public_key):
            logger.debug(f"{author_public_key.to_bech32()=} was published already. No need to do it again")
            return
        dm = AccouncementDM(
            public_key_bech32=author_public_key.to_bech32(),
            event=None,
            use_compression=self.use_compression,
            created_at=datetime.now(),
        )
        self.dm_connection.send(dm, self.my_public_key())
        logger.debug(f"done publish_public_key {self.my_public_key().to_bech32()=}")

    def publish_trust_me_back(self, author_public_key: PublicKey, recipient_public_key: PublicKey):
        dm = AccouncementDM(
            public_key_bech32=author_public_key.to_bech32(),
            please_trust_public_key_bech32=recipient_public_key.to_bech32(),
            event=None,
            use_compression=self.use_compression,
            created_at=datetime.now(),
        )
        self.dm_connection.send(dm, self.my_public_key())

    def subscribe(self, on_done: Callable[[str | None], None] | None = None):
        def on_done_callback(subscription_id: str | None):
            logger.debug(f"{self.__class__.__name__}  Finished subscribed to: {subscription_id}")
            if on_done:
                on_done(subscription_id)

        self.dm_connection.subscribe(start_time=self.sync_start, on_done=on_done_callback)

    def dump(self):
        return {
            # start_time saves the last shutdown time
            # the next starttime is the current time
            "sync_start": None,  # the nostr protocol should always sync everything
            "dm_connection_dump": self.dm_connection.dump(),
            "use_compression": self.use_compression,
            "network": self.network.name,
        }

    @classmethod
    def from_dump(
        cls,
        d: dict,
        loop_in_thread: LoopInThread | None,
    ) -> "NostrProtocol":
        # start_time saves the last shutdown time
        d["sync_start"] = (
            datetime.fromtimestamp(d["sync_start"]) if ("sync_start" in d) and d["sync_start"] else None
        )
        d["network"] = bdk.Network[d["network"]]
        return cls(**filtered_for_init(d, cls), loop_in_thread=loop_in_thread)


class GroupChat(BaseProtocol):
    signal_dm = cast(SignalProtocol[[ChatDM]], pyqtSignal(ChatDM))

    def __init__(
        self,
        network: bdk.Network,
        sync_start: datetime | None,
        loop_in_thread: LoopInThread | None,
        keys: Keys | None = None,
        dm_connection_dump: dict | None = None,
        members: list[PublicKey] | None = None,
        use_compression=DEFAULT_USE_COMPRESSION,
        aliases: dict[str, str] | None = None,
        parent: QObject | None = None,
    ) -> None:
        "Either keys or dm_connection_dump must be given"
        self.members: list[PublicKey] = members if members else []
        self.aliases = aliases if aliases else {}
        self.use_compression = use_compression
        self.nip17_time_uncertainty = timedelta(
            days=2
        )  # 2 days according to https://github.com/nostr-protocol/nips/blob/master/17.md#encrypting
        super().__init__(
            keys=keys,
            dm_connection_dump=dm_connection_dump,
            sync_start=sync_start,
            parent=parent,
            network=network,
            loop_in_thread=loop_in_thread,
        )

    def get_currently_allowed(self) -> set[str]:
        return set([member.to_bech32() for member in self.members_including_me()])

    def from_serialized(self, base85_encoded_data: str) -> ChatDM:
        return ChatDM.from_serialized(base85_encoded_data, network=self.network)

    def add_member(self, new_member: PublicKey):
        if new_member.to_bech32() not in [k.to_bech32() for k in self.members]:
            self.members.append(new_member)
            # because NIP17, i only need to watch stuff that goes to me, no matter from whom
            # self.dm_connection.subscribe( new_member)
            logger.debug(f"Add {new_member.to_bech32()=} as trusted")

    def remove_member(self, remove_member: PublicKey):
        members_bech32 = [k.to_bech32() for k in self.members]
        if remove_member.to_bech32() in members_bech32:
            self.members.pop(members_bech32.index(remove_member.to_bech32()))
            self.dm_connection.unsubscribe([remove_member])
            logger.debug(f"Removed {remove_member.to_bech32()=}")

    def send_to(
        self,
        dm: ChatDM,
        recipients: list[PublicKey],
        send_also_to_me=True,
        on_publish_result: Callable[[str, EventId | Exception | None], None] | None = None,
        on_self_published: Callable[[EventId | Exception | None], None] | None = None,
    ):
        for public_key in recipients:
            public_key_bech32 = public_key.to_bech32()
            self.dm_connection.send(
                dm,
                public_key,
                on_done=(partial(on_publish_result, public_key_bech32) if on_publish_result else None),
            )
            logger.debug(f"Send to {public_key.to_bech32()=}")

        if not self.members or send_also_to_me:
            self.dm_connection.send(dm, self.my_public_key(), on_done=on_self_published)

    def send(
        self,
        dm: ChatDM,
        send_also_to_me=True,
        on_publish_result: Callable[[str, EventId | Exception | None], None] | None = None,
        on_self_published: Callable[[EventId | Exception | None], None] | None = None,
    ):
        self.send_to(
            dm=dm,
            recipients=self.members,
            send_also_to_me=send_also_to_me,
            on_publish_result=on_publish_result,
            on_self_published=on_self_published,
        )

    def members_including_me(self):
        return self.members + [self.my_public_key()]

    def subscribe(self, on_done: Callable[[str | None], None] | None = None):
        def on_done_callback(subscription_id: str | None):
            logger.debug(f"{self.__class__.__name__}  Successfully subscribed to {subscription_id}")
            if on_done:
                on_done(subscription_id)

        start_time = self.sync_start - self.nip17_time_uncertainty if self.sync_start else self.sync_start
        self.dm_connection.subscribe(start_time=start_time, on_done=on_done_callback)

    def dump(self):
        forbidden_data_types = [DataType.LabelsBip329]
        return {
            # start_time saves the last shutdown time
            # the next start_time is the current time
            "sync_start": datetime.now().timestamp(),
            "dm_connection_dump": self.dm_connection.dump(forbidden_data_types=forbidden_data_types),
            "members": [member.to_bech32() for member in self.members],
            "use_compression": self.use_compression,
            "network": self.network.name,
            "aliases": self.aliases,
        }

    @classmethod
    def from_dump(
        cls,
        d: dict,
        loop_in_thread: LoopInThread | None,
    ) -> "GroupChat":
        # start_time saves the last shutdown time
        d["sync_start"] = (
            datetime.fromtimestamp(d["sync_start"]) if ("sync_start" in d) and d["sync_start"] else None
        )
        d["network"] = bdk.Network[d["network"]]
        d["members"] = [PublicKey.parse(pk) for pk in d["members"]]
        return cls(**filtered_for_init(d, cls), loop_in_thread=loop_in_thread)

    def renew_own_key(self, keys: Keys | None = None):
        # send new key to memebers
        for member in self.members:
            # run this blocking such that you ensure the messages are out
            # before you reset the connection
            self.dm_connection.async_thread.queue_coroutine(
                self.dm_connection.async_dm_connection.send(
                    ChatDM(
                        event=None,
                        label=ChatLabel.DeleteMeRequest,
                        description="",
                        use_compression=self.use_compression,
                        created_at=datetime.now(),
                    ),
                    member,
                )
            )

        keys = keys if keys else Keys.generate()
        self.refresh_dm_connection(keys)

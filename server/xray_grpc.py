import logging

import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

logger = logging.getLogger(__name__)


def _build_xray_protobuf_classes():
    pool = descriptor_pool.Default()
    files = []

    f_typed = descriptor_pb2.FileDescriptorProto()
    f_typed.name = "xray/common/serial/typed_message.proto"
    f_typed.package = "xray.common.serial"
    f_typed.syntax = "proto3"
    m_tm = f_typed.message_type.add()
    m_tm.name = "TypedMessage"
    for idx, (fname, ftype) in enumerate(
        [("type", descriptor_pb2.FieldDescriptorProto.TYPE_STRING),
         ("value", descriptor_pb2.FieldDescriptorProto.TYPE_BYTES)],
        start=1,
    ):
        fld = m_tm.field.add()
        fld.name, fld.number, fld.type = fname, idx, ftype
        fld.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
    files.append(f_typed)

    f_user = descriptor_pb2.FileDescriptorProto()
    f_user.name = "xray/common/protocol/user.proto"
    f_user.package = "xray.common.protocol"
    f_user.syntax = "proto3"
    f_user.dependency.append("xray/common/serial/typed_message.proto")
    m_user = f_user.message_type.add()
    m_user.name = "User"
    for num, fname, ftype, tname in [
        (1, "level", descriptor_pb2.FieldDescriptorProto.TYPE_UINT32, None),
        (2, "email", descriptor_pb2.FieldDescriptorProto.TYPE_STRING, None),
        (3, "account", descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE, ".xray.common.serial.TypedMessage"),
    ]:
        fld = m_user.field.add()
        fld.name, fld.number, fld.type = fname, num, ftype
        fld.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
        if tname:
            fld.type_name = tname
    files.append(f_user)

    f_vless = descriptor_pb2.FileDescriptorProto()
    f_vless.name = "xray/proxy/vless/account.proto"
    f_vless.package = "xray.proxy.vless"
    f_vless.syntax = "proto3"
    m_vless = f_vless.message_type.add()
    m_vless.name = "Account"
    for idx, fname in enumerate(["id", "flow", "encryption"], start=1):
        fld = m_vless.field.add()
        fld.name, fld.number = fname, idx
        fld.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
        fld.type = descriptor_pb2.FieldDescriptorProto.TYPE_STRING
    files.append(f_vless)

    f_pm = descriptor_pb2.FileDescriptorProto()
    f_pm.name = "xray/app/proxyman/command/command.proto"
    f_pm.package = "xray.app.proxyman.command"
    f_pm.syntax = "proto3"
    f_pm.dependency.extend(["xray/common/serial/typed_message.proto", "xray/common/protocol/user.proto"])

    m_add = f_pm.message_type.add()
    m_add.name = "AddUserOperation"
    fa = m_add.field.add()
    fa.name, fa.number = "user", 1
    fa.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
    fa.type = descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE
    fa.type_name = ".xray.common.protocol.User"

    m_rem = f_pm.message_type.add()
    m_rem.name = "RemoveUserOperation"
    fr = m_rem.field.add()
    fr.name, fr.number = "email", 1
    fr.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
    fr.type = descriptor_pb2.FieldDescriptorProto.TYPE_STRING

    m_alt_req = f_pm.message_type.add()
    m_alt_req.name = "AlterInboundRequest"
    for num, fname, ftype, tname in [
        (1, "tag", descriptor_pb2.FieldDescriptorProto.TYPE_STRING, None),
        (2, "operation", descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE, ".xray.common.serial.TypedMessage"),
    ]:
        fld = m_alt_req.field.add()
        fld.name, fld.number, fld.type = fname, num, ftype
        fld.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
        if tname:
            fld.type_name = tname
    m_alt_resp = f_pm.message_type.add()
    m_alt_resp.name = "AlterInboundResponse"
    files.append(f_pm)

    f_st = descriptor_pb2.FileDescriptorProto()
    f_st.name = "xray/app/stats/command/command.proto"
    f_st.package = "xray.app.stats.command"
    f_st.syntax = "proto3"

    m_stat = f_st.message_type.add()
    m_stat.name = "Stat"
    for num, fname, ftype in [
        (1, "name", descriptor_pb2.FieldDescriptorProto.TYPE_STRING),
        (2, "value", descriptor_pb2.FieldDescriptorProto.TYPE_INT64),
    ]:
        fld = m_stat.field.add()
        fld.name, fld.number, fld.type = fname, num, ftype
        fld.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL

    m_qs_req = f_st.message_type.add()
    m_qs_req.name = "QueryStatsRequest"
    for num, fname, ftype in [
        (1, "pattern", descriptor_pb2.FieldDescriptorProto.TYPE_STRING),
        (2, "reset", descriptor_pb2.FieldDescriptorProto.TYPE_BOOL),
    ]:
        fld = m_qs_req.field.add()
        fld.name, fld.number, fld.type = fname, num, ftype
        fld.label = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL

    m_qs_resp = f_st.message_type.add()
    m_qs_resp.name = "QueryStatsResponse"
    qsr1 = m_qs_resp.field.add()
    qsr1.name, qsr1.number = "stat", 1
    qsr1.label = descriptor_pb2.FieldDescriptorProto.LABEL_REPEATED
    qsr1.type = descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE
    qsr1.type_name = ".xray.app.stats.command.Stat"
    files.append(f_st)

    for fd in files:
        try:
            pool.FindFileByName(fd.name)
        except KeyError:
            pool.AddSerializedFile(fd.SerializeToString())

    names = [
        "xray.common.serial.TypedMessage",
        "xray.common.protocol.User",
        "xray.proxy.vless.Account",
        "xray.app.proxyman.command.AddUserOperation",
        "xray.app.proxyman.command.RemoveUserOperation",
        "xray.app.proxyman.command.AlterInboundRequest",
        "xray.app.proxyman.command.AlterInboundResponse",
        "xray.app.stats.command.QueryStatsRequest",
        "xray.app.stats.command.QueryStatsResponse",
    ]
    return {
        ("VlessAccount" if "vless" in n else n.split(".")[-1]): message_factory.GetMessageClass(
            pool.FindMessageTypeByName(n)
        )
        for n in names
    }


_PB = _build_xray_protobuf_classes()


class XrayGrpcClient:
    def __init__(self, grpc_addr: str):
        self.grpc_addr = grpc_addr

    async def add_vless_user(self, inbound_tag: str, email: str, uuid: str) -> None:
        account = _PB["VlessAccount"](id=uuid, flow="", encryption="none")
        user = _PB["User"](
            level=0,
            email=email,
            account=_PB["TypedMessage"](type="xray.proxy.vless.Account", value=account.SerializeToString()),
        )
        op = _PB["AddUserOperation"](user=user)
        req = _PB["AlterInboundRequest"](
            tag=inbound_tag,
            operation=_PB["TypedMessage"](
                type="xray.app.proxyman.command.AddUserOperation", value=op.SerializeToString()
            ),
        )
        async with grpc.aio.insecure_channel(self.grpc_addr) as ch:
            call = ch.unary_unary(
                "/xray.app.proxyman.command.HandlerService/AlterInbound",
                request_serializer=lambda m: m.SerializeToString(),
                response_deserializer=_PB["AlterInboundResponse"].FromString,
            )
            try:
                await call(req, timeout=5.0)
            except grpc.aio.AioRpcError as exc:
                if "already exists" not in (exc.details() or "").lower():
                    logger.warning("gRPC add_vless_user(%s, %s): %s", inbound_tag, email, exc.details())

    async def remove_user(self, inbound_tag: str, email: str) -> None:
        op = _PB["RemoveUserOperation"](email=email)
        req = _PB["AlterInboundRequest"](
            tag=inbound_tag,
            operation=_PB["TypedMessage"](
                type="xray.app.proxyman.command.RemoveUserOperation", value=op.SerializeToString()
            ),
        )
        async with grpc.aio.insecure_channel(self.grpc_addr) as ch:
            call = ch.unary_unary(
                "/xray.app.proxyman.command.HandlerService/AlterInbound",
                request_serializer=lambda m: m.SerializeToString(),
                response_deserializer=_PB["AlterInboundResponse"].FromString,
            )
            try:
                await call(req, timeout=5.0)
            except grpc.aio.AioRpcError as exc:
                if "not found" not in (exc.details() or "").lower():
                    logger.warning("gRPC remove_user(%s, %s): %s", inbound_tag, email, exc.details())

    async def query_user_stats(self, reset: bool = True) -> dict[str, tuple[int, int]]:
        req = _PB["QueryStatsRequest"](pattern="user>>>", reset=reset)
        async with grpc.aio.insecure_channel(self.grpc_addr) as ch:
            call = ch.unary_unary(
                "/xray.app.stats.command.StatsService/QueryStats",
                request_serializer=lambda m: m.SerializeToString(),
                response_deserializer=_PB["QueryStatsResponse"].FromString,
            )
            resp = await call(req, timeout=5.0)

        usage: dict[str, list[int]] = {}
        for stat in resp.stat:
            parts = stat.name.split(">>>")
            if len(parts) == 4 and parts[0] == "user" and parts[2] == "traffic":
                email, direction = parts[1], parts[3]
                if email not in usage:
                    usage[email] = [0, 0]
                if direction == "uplink":
                    usage[email][0] += int(stat.value)
                elif direction == "downlink":
                    usage[email][1] += int(stat.value)
        return {k: (v[0], v[1]) for k, v in usage.items()}

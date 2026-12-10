// Registered, backpressure-preserving OOC boundary for the production M2.
import FIFOF :: *;
import Connectable :: *;
import CommonTypes :: *;
import TxTypes :: *;
import PacketAssembly :: *;

interface PacketAssemblyTop;
    interface PipeIn#(MessageContext) contextPipeIn;
    interface PipeIn#(MessagePayloadBeat) messagePayloadPipeIn;
    interface PipeOut#(PacketDescriptor) descriptorPipeOut;
    interface PipeOut#(PacketPayloadBeat) packetPayloadPipeOut;
endinterface

(* synthesize *)
module mkPacketAssemblyTop(PacketAssemblyTop);
    let packetizer <- mkPacketAssemblyEngine;
    FIFOF#(MessageContext) boundary_context <- mkSizedFIFOF(2);
    FIFOF#(MessagePayloadBeat) boundary_input <- mkSizedFIFOF(2);
    FIFOF#(PacketDescriptor) boundary_descriptor <- mkSizedFIFOF(2);
    FIFOF#(PacketPayloadBeat) boundary_output <- mkSizedFIFOF(2);
    mkConnection(toPipeOut(boundary_context), packetizer.contextIn);
    mkConnection(toPipeOut(boundary_input), packetizer.payloadIn);
    mkConnection(packetizer.descriptorOut, toPipeIn(boundary_descriptor));
    mkConnection(packetizer.payloadOut, toPipeIn(boundary_output));
    interface contextPipeIn = toPipeIn(boundary_context);
    interface messagePayloadPipeIn = toPipeIn(boundary_input);
    interface descriptorPipeOut = toPipeOut(boundary_descriptor);
    interface packetPayloadPipeOut = toPipeOut(boundary_output);
endmodule

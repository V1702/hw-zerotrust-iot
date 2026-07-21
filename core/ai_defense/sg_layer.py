"""Serialization-safe StopGradient layer for the V6 AM-CPA aux gate.

The V6 open-set aux gate (raw88 clock-phase detector) is grafted onto the frozen
v5 CNN. Its sigmoid output ``a`` must be forward-identical but gradient-blocked:
without the block, untargeted PGD rides the aux gate's smooth loss-increasing
channel and inflates the G3 any-misclass metric (attacks scatter into UNKNOWN —
still DETECTED, but counted as misclass). ``tf.stop_gradient`` cuts that channel
so PGD's backward pass sees only ``(1-a)*dp_main/dx`` (a positive rescale of v5's
gradient), reverting G3 to the v5 baseline (~0.20).

Implemented as a *registered custom layer* rather than a ``Lambda(lambda ...)``
because Keras 3 refuses to deserialize Python-lambda Lambda layers under the
default ``safe_mode`` (the whole eval harness calls bare ``load_model(path)`` with
no ``custom_objects``/``safe_mode`` override). A layer registered via
``register_keras_serializable`` lives in the global custom-object registry, so any
process that has imported this module can load a V6 model with a plain
``load_model`` — no safe_mode flag, no custom_objects dict.

KNOWN LIMITATION (documented, honesty norm): stop_gradient is *gradient masking*
against standard ART PGD. An adaptive BPDA attacker could approximate the aux
channel's backward pass. The BPDA-resistant real defense is the FORWARD UNKNOWN
route (attacks under attack still get flagged via class 8 -> fn_under_attack
improved 0.0232 -> 0.0156). A BPDA-aware re-eval is future work.
"""
from __future__ import annotations

import tensorflow as tf
import keras  # Keras 3; tf.keras aliases this same package (shared registry)


@keras.saving.register_keras_serializable(package="ztd", name="StopGradient")
class StopGradient(keras.layers.Layer):
    """Forward-identity, gradient-blocking layer: ``y = stop_gradient(x)``."""

    def call(self, inputs):
        return tf.stop_gradient(inputs)

    def compute_output_shape(self, input_shape):
        return input_shape

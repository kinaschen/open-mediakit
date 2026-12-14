# Adapted from xinntao/Real-ESRGAN, realesrgan/archs/srvgg_arch.py.
# Copyright (c) 2021, Xintao Wang. BSD-3-Clause; see LICENSE in this directory.
from torch import nn
from torch.nn import functional as F


class SRVGGNetCompact(nn.Module):
    """The official 32-convolution, 64-channel general-x4v3 architecture."""

    def __init__(self):
        super().__init__()
        self.body = nn.ModuleList([nn.Conv2d(3, 64, 3, 1, 1), nn.PReLU(64)])
        for _ in range(32):
            self.body.extend([nn.Conv2d(64, 64, 3, 1, 1), nn.PReLU(64)])
        self.body.append(nn.Conv2d(64, 3 * 4 * 4, 3, 1, 1))
        self.upsampler = nn.PixelShuffle(4)

    def forward(self, x):
        out = x
        for layer in self.body:
            out = layer(out)
        return self.upsampler(out) + F.interpolate(x, scale_factor=4, mode="nearest")

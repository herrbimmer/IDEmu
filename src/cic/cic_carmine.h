/* SPDX-License-Identifier: GPL-2.0-or-later (part of a QEMU build) */
#ifndef IDEMU_CIC_CARMINE_H
#define IDEMU_CIC_CARMINE_H

typedef void (*CarmineDirty)(void *opaque, uint32_t addr, uint32_t len);
/* runs a display list (count words, little endian); returns true if it ends with an interrupt request */
bool carmine_exec(uint8_t *vram, const uint32_t *list, uint32_t count, CarmineDirty dirty, void *opaque);

#endif

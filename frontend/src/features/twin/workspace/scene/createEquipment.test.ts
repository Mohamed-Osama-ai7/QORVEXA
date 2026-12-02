import { describe, expect, it } from 'vitest'
import type { EquipmentKind } from '../model/types'
import { createEquipmentVisual, disposeEquipmentVisual } from './createEquipment'
import { createFactoryScene } from './createFactoryScene'

const KINDS: EquipmentKind[] = [
  'compressor',
  'motor',
  'reservoir',
  'pipeline',
  'valve',
  'cooler',
  'control_panel',
  'pump',
]

describe('procedural equipment scene', () => {
  it('builds every supported equipment kind with a stable scene binding', () => {
    for (const kind of KINDS) {
      const visual = createEquipmentVisual(kind, `node-${kind}`)
      expect(visual.group.userData.equipmentId).toBe(`node-${kind}`)
      expect(visual.group.children.length).toBeGreaterThan(0)
      expect(visual.basePosition).toBeDefined()
      disposeEquipmentVisual(visual)
    }
  })

  it('exposes animated parts and flow markers', () => {
    const compressor = createEquipmentVisual('compressor', 'compressor')
    expect(compressor.rotor).toBeDefined()
    expect(compressor.gaugeNeedle).toBeDefined()
    expect(compressor.beacon).toBeDefined()
    disposeEquipmentVisual(compressor)

    const pipeline = createEquipmentVisual('pipeline', 'pipeline')
    expect(pipeline.flowMarkers).toHaveLength(7)
    disposeEquipmentVisual(pipeline)
  })

  it('builds the factory scene with LOD levels and instanced floor details', () => {
    const factory = createFactoryScene()
    expect(factory.equipment.size).toBe(7)
    expect(factory.labelAnchors.size).toBe(7)
    expect(factory.packageGroup.children).toHaveLength(7)
    for (const visual of factory.equipment.values()) {
      expect(visual.lod).toBeDefined()
      expect(visual.lod?.levels.length).toBeGreaterThan(1)
    }
    const instanced = factory.root.getObjectByName('instanced-floor-bolts')
    expect(instanced).toBeDefined()
    for (const visual of factory.equipment.values()) disposeEquipmentVisual(visual)
  })
})

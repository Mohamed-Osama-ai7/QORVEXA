import * as THREE from 'three'
import type { EquipmentKind } from '../model/types'

export interface EquipmentVisual {
  id: string
  kind: EquipmentKind
  group: THREE.Group
  lod?: THREE.LOD
  lowDetailMaterial?: THREE.MeshStandardMaterial
  rotor?: THREE.Object3D
  gaugeNeedle?: THREE.Object3D
  beacon?: THREE.Mesh
  statusMaterials: THREE.MeshStandardMaterial[]
  heatMaterials: THREE.MeshStandardMaterial[]
  flowMarkers: THREE.Mesh[]
  basePosition: THREE.Vector3
}

const COLORS = {
  steel: 0x6b7a90,
  darkSteel: 0x354255,
  panel: 0x1a2638,
  yellow: 0xd6a21a,
  cyan: 0x38bdf8,
  green: 0x22c55e,
  amber: 0xf59e0b,
  red: 0xef4444,
  screen: 0x0e7490,
}

function material(
  color: number,
  options: { metalness?: number; roughness?: number; emissive?: number; emissiveIntensity?: number } = {},
): THREE.MeshStandardMaterial {
  return new THREE.MeshStandardMaterial({
    color,
    metalness: options.metalness ?? 0.55,
    roughness: options.roughness ?? 0.45,
    emissive: options.emissive ?? 0x000000,
    emissiveIntensity: options.emissiveIntensity ?? 0,
  })
}

function box(
  width: number,
  height: number,
  depth: number,
  mat: THREE.Material,
  position: [number, number, number],
): THREE.Mesh {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(width, height, depth), mat)
  mesh.position.set(...position)
  mesh.castShadow = true
  mesh.receiveShadow = true
  return mesh
}

function cylinder(
  radiusTop: number,
  radiusBottom: number,
  height: number,
  mat: THREE.Material,
  position: [number, number, number],
  rotationZ = 0,
  segments = 24,
): THREE.Mesh {
  const mesh = new THREE.Mesh(
    new THREE.CylinderGeometry(radiusTop, radiusBottom, height, segments),
    mat,
  )
  mesh.position.set(...position)
  mesh.rotation.z = rotationZ
  mesh.castShadow = true
  mesh.receiveShadow = true
  return mesh
}

function pipe(
  from: THREE.Vector3,
  to: THREE.Vector3,
  radius: number,
  mat: THREE.Material,
): THREE.Mesh {
  const direction = new THREE.Vector3().subVectors(to, from)
  const length = direction.length()
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, length, 14), mat)
  mesh.position.copy(from).add(to).multiplyScalar(0.5)
  mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.normalize())
  mesh.castShadow = true
  mesh.receiveShadow = true
  return mesh
}

function statusLamp(
  position: [number, number, number],
  radius = 0.09,
): { mesh: THREE.Mesh; material: THREE.MeshStandardMaterial } {
  const mat = material(COLORS.green, {
    emissive: COLORS.green,
    emissiveIntensity: 1.2,
    metalness: 0.1,
    roughness: 0.3,
  })
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(radius, 12, 10), mat)
  mesh.position.set(...position)
  return { mesh, material: mat }
}

function gauge(position: [number, number, number]): {
  group: THREE.Group
  needle: THREE.Object3D
} {
  const group = new THREE.Group()
  group.position.set(...position)
  const face = new THREE.Mesh(
    new THREE.CylinderGeometry(0.2, 0.2, 0.06, 24),
    material(0xe2e8f0, { metalness: 0.1, roughness: 0.6 }),
  )
  face.rotation.x = Math.PI / 2
  group.add(face)
  const rim = new THREE.Mesh(
    new THREE.TorusGeometry(0.2, 0.025, 8, 24),
    material(COLORS.darkSteel, { metalness: 0.8, roughness: 0.3 }),
  )
  group.add(rim)
  const needle = new THREE.Group()
  const needleMesh = box(
    0.018,
    0.16,
    0.012,
    material(COLORS.red, { metalness: 0.1, roughness: 0.4, emissive: COLORS.red, emissiveIntensity: 0.2 }),
    [0, 0.07, 0.045],
  )
  needle.add(needleMesh)
  group.add(needle)
  return { group, needle }
}

function createCompressor(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const steel = material(COLORS.steel)
  const dark = material(COLORS.darkSteel, { roughness: 0.55 })
  const accent = material(COLORS.yellow, { metalness: 0.3, roughness: 0.5 })

  group.add(box(4.6, 0.24, 2.5, dark, [0, 0.12, 0]))
  group.add(box(4.2, 0.08, 2.1, accent, [0, 0.27, 0]))
  group.add(cylinder(0.86, 0.86, 3.0, steel, [0.35, 1.25, 0], Math.PI / 2, 32))
  group.add(cylinder(0.92, 0.92, 0.18, dark, [1.9, 1.25, 0], Math.PI / 2, 32))
  group.add(cylinder(0.92, 0.92, 0.18, dark, [-1.2, 1.25, 0], Math.PI / 2, 32))
  group.add(cylinder(0.34, 0.34, 1.1, dark, [-1.85, 1.25, 0], Math.PI / 2, 20))

  const rotor = new THREE.Group()
  rotor.position.set(-2.45, 1.25, 0)
  const hub = cylinder(0.12, 0.12, 0.18, dark, [0, 0, 0], 0, 12)
  rotor.add(hub)
  for (let blade = 0; blade < 8; blade += 1) {
    const angle = (blade / 8) * Math.PI * 2
    const mesh = box(0.08, 0.62, 0.14, steel, [0, Math.cos(angle) * 0.32, Math.sin(angle) * 0.32])
    mesh.rotation.x = angle
    rotor.add(mesh)
  }
  group.add(rotor)

  group.add(pipe(new THREE.Vector3(0.35, 1.95, 0), new THREE.Vector3(0.35, 2.65, 0), 0.16, steel))
  group.add(pipe(new THREE.Vector3(0.35, 2.65, 0), new THREE.Vector3(1.9, 2.65, 0), 0.16, steel))
  group.add(pipe(new THREE.Vector3(1.9, 2.65, 0), new THREE.Vector3(1.9, 1.9, 0), 0.16, steel))

  const gaugeA = gauge([0.35, 2.05, 0.9])
  group.add(gaugeA.group)
  const gaugeB = gauge([1.15, 1.55, 0.9])
  group.add(gaugeB.group)

  const lamp = statusLamp([0.35, 2.82, 0])
  group.add(lamp.mesh)

  group.add(box(0.9, 0.42, 0.06, dark, [0.35, 1.6, 1.05]))
  group.add(box(1.8, 0.08, 0.08, accent, [-0.1, 0.62, 1.25]))
  group.add(box(1.8, 0.08, 0.08, accent, [-0.1, 0.62, -1.25]))
  for (const x of [-0.9, 0, 0.9]) {
    group.add(cylinder(0.045, 0.045, 0.5, accent, [x, 0.5, 1.25], 0, 8))
    group.add(cylinder(0.045, 0.045, 0.5, accent, [x, 0.5, -1.25], 0, 8))
  }

  return {
    id,
    kind: 'compressor',
    group,
    rotor,
    gaugeNeedle: gaugeA.needle,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

function createMotor(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const steel = material(COLORS.steel)
  const dark = material(COLORS.darkSteel, { roughness: 0.55 })

  group.add(box(2.3, 0.2, 1.7, dark, [0, 0.1, 0]))
  group.add(cylinder(0.62, 0.62, 1.9, steel, [0, 0.95, 0], Math.PI / 2, 28))
  for (let fin = 0; fin < 9; fin += 1) {
    group.add(box(0.06, 1.28, 1.28, dark, [-0.75 + fin * 0.18, 0.95, 0]))
  }
  group.add(box(0.7, 0.32, 0.55, dark, [0.1, 1.62, 0]))
  group.add(cylinder(0.34, 0.34, 0.3, dark, [1.05, 0.95, 0], Math.PI / 2, 18))

  const rotor = new THREE.Group()
  rotor.position.set(1.28, 0.95, 0)
  rotor.add(cylinder(0.28, 0.28, 0.06, dark, [0, 0, 0], 0, 18))
  for (let blade = 0; blade < 7; blade += 1) {
    const angle = (blade / 7) * Math.PI * 2
    const mesh = box(0.05, 0.46, 0.12, steel, [0, Math.cos(angle) * 0.22, Math.sin(angle) * 0.22])
    mesh.rotation.x = angle
    rotor.add(mesh)
  }
  group.add(rotor)

  const lamp = statusLamp([0.1, 1.82, 0])
  group.add(lamp.mesh)
  group.add(pipe(new THREE.Vector3(0, 1.5, 0.5), new THREE.Vector3(0, 2.1, 0.5), 0.08, dark))

  return {
    id,
    kind: 'motor',
    group,
    rotor,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [steel],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

function createReservoir(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const steel = material(0x7c8ba1, { metalness: 0.65, roughness: 0.35 })
  const dark = material(COLORS.darkSteel)
  const accent = material(COLORS.yellow, { metalness: 0.3, roughness: 0.5 })

  group.add(cylinder(1.18, 1.18, 3.1, steel, [0, 1.85, 0], 0, 40))
  const top = new THREE.Mesh(new THREE.SphereGeometry(1.18, 40, 18, 0, Math.PI * 2, 0, Math.PI / 2), steel)
  top.position.set(0, 3.4, 0)
  top.castShadow = true
  group.add(top)
  const bottom = new THREE.Mesh(new THREE.SphereGeometry(1.18, 40, 18, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2), steel)
  bottom.position.set(0, 0.3, 0)
  bottom.castShadow = true
  group.add(bottom)

  for (const [x, z] of [
    [-0.8, -0.8],
    [0.8, -0.8],
    [-0.8, 0.8],
    [0.8, 0.8],
  ] as const) {
    group.add(cylinder(0.1, 0.12, 0.5, dark, [x, 0.25, z], 0, 10))
    group.add(box(0.4, 0.08, 0.4, dark, [x, 0.05, z]))
  }

  group.add(pipe(new THREE.Vector3(0, 3.4, 0), new THREE.Vector3(0, 4.0, 0), 0.14, dark))
  group.add(pipe(new THREE.Vector3(0, 4.0, 0), new THREE.Vector3(-1.5, 4.0, 0), 0.14, dark))
  group.add(pipe(new THREE.Vector3(-1.5, 4.0, 0), new THREE.Vector3(-1.5, 1.5, 0), 0.14, dark))

  const gaugeA = gauge([1.12, 2.2, 0])
  group.add(gaugeA.group)
  const lamp = statusLamp([0, 4.12, 0])
  group.add(lamp.mesh)

  for (const y of [1.0, 2.7]) {
    const band = new THREE.Mesh(new THREE.TorusGeometry(1.2, 0.035, 8, 40), accent)
    band.rotation.x = Math.PI / 2
    band.position.y = y
    group.add(band)
  }
  group.add(box(0.65, 0.35, 0.06, dark, [0, 2.0, 1.2]))

  return {
    id,
    kind: 'reservoir',
    group,
    gaugeNeedle: gaugeA.needle,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

function createPipeline(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const pipeMat = material(0x8191a8, { metalness: 0.7, roughness: 0.3 })
  const dark = material(COLORS.darkSteel)
  const flowMaterial = new THREE.MeshBasicMaterial({
    color: COLORS.cyan,
    transparent: true,
    opacity: 0.8,
  })

  const start = new THREE.Vector3(-3.4, 1.35, 0)
  const end = new THREE.Vector3(3.8, 1.35, 0)
  group.add(pipe(start, end, 0.22, pipeMat))
  group.add(pipe(new THREE.Vector3(3.8, 1.35, 0), new THREE.Vector3(3.8, 2.4, 0), 0.22, pipeMat))
  group.add(pipe(new THREE.Vector3(-3.4, 1.35, 0), new THREE.Vector3(-3.4, 2.3, 0), 0.22, pipeMat))

  for (let index = 0; index < 6; index += 1) {
    const x = -3 + index * 1.3
    group.add(box(0.14, 0.9, 0.14, dark, [x, 0.55, 0]))
    group.add(box(0.5, 0.08, 0.5, dark, [x, 0.08, 0]))
  }

  const flowMarkers: THREE.Mesh[] = []
  for (let index = 0; index < 7; index += 1) {
    const marker = new THREE.Mesh(new THREE.TorusGeometry(0.24, 0.035, 6, 16), flowMaterial)
    marker.rotation.y = Math.PI / 2
    marker.position.set(start.x + index * 1.0, start.y, start.z)
    marker.userData.flowIndex = index
    group.add(marker)
    flowMarkers.push(marker)
  }

  const lamp = statusLamp([0, 1.85, 0.3])
  group.add(lamp.mesh)
  return {
    id,
    kind: 'pipeline',
    group,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [],
    flowMarkers,
    basePosition: group.position.clone(),
  }
}

function createValve(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const steel = material(COLORS.steel)
  const dark = material(COLORS.darkSteel)
  const accent = material(COLORS.yellow, { metalness: 0.4, roughness: 0.4 })

  group.add(cylinder(0.34, 0.34, 0.55, steel, [0, 0, 0], 0, 18))
  group.add(cylinder(0.46, 0.46, 0.12, dark, [0, 0.34, 0], 0, 18))
  group.add(cylinder(0.46, 0.46, 0.12, dark, [0, -0.34, 0], 0, 18))
  group.add(cylinder(0.08, 0.08, 0.5, dark, [0, 0.6, 0], 0, 10))

  const wheel = new THREE.Group()
  wheel.position.set(0, 0.9, 0)
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.3, 0.035, 8, 24), accent)
  ring.rotation.x = Math.PI / 2
  wheel.add(ring)
  for (let spoke = 0; spoke < 4; spoke += 1) {
    const mesh = box(0.05, 0.05, 0.58, accent, [0, 0, 0])
    mesh.rotation.y = (spoke / 4) * Math.PI
    wheel.add(mesh)
  }
  group.add(wheel)

  const lamp = statusLamp([0, 1.15, 0], 0.07)
  group.add(lamp.mesh)

  return {
    id,
    kind: 'valve',
    group,
    rotor: wheel,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

function createCooler(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const shell = material(0x64748b, { metalness: 0.5, roughness: 0.5 })
  const dark = material(COLORS.darkSteel)
  const fins = material(0x94a3b8, { metalness: 0.7, roughness: 0.35 })

  group.add(box(2.3, 1.45, 1.2, shell, [0, 0.9, 0]))
  for (let fin = 0; fin < 12; fin += 1) {
    group.add(box(0.05, 1.2, 1.0, fins, [-0.95 + fin * 0.17, 0.9, 0]))
  }
  group.add(cylinder(0.14, 0.14, 1.0, dark, [-1.2, 1.4, 0], Math.PI / 2, 12))
  group.add(cylinder(0.14, 0.14, 1.0, dark, [1.2, 1.4, 0], Math.PI / 2, 12))

  const rotor = new THREE.Group()
  rotor.position.set(0, 1.75, 0.62)
  rotor.add(cylinder(0.1, 0.1, 0.08, dark, [0, 0, 0], 0, 10))
  for (let blade = 0; blade < 6; blade += 1) {
    const angle = (blade / 6) * Math.PI * 2
    const mesh = box(0.06, 0.42, 0.12, fins, [0, Math.cos(angle) * 0.2, Math.sin(angle) * 0.2])
    mesh.rotation.x = angle
    rotor.add(mesh)
  }
  group.add(rotor)

  const lamp = statusLamp([0.9, 1.68, 0.4], 0.07)
  group.add(lamp.mesh)
  return {
    id,
    kind: 'cooler',
    group,
    rotor,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [shell],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

function createControlPanel(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const shell = material(COLORS.panel, { metalness: 0.3, roughness: 0.6 })
  const dark = material(COLORS.darkSteel)
  const screenMaterial = material(COLORS.screen, {
    emissive: COLORS.screen,
    emissiveIntensity: 0.6,
    metalness: 0.1,
    roughness: 0.3,
  })

  group.add(box(1.5, 2.1, 0.7, shell, [0, 1.15, 0]))
  group.add(box(1.2, 0.62, 0.04, screenMaterial, [0, 1.55, 0.37]))
  for (let row = 0; row < 3; row += 1) {
    for (let column = 0; column < 4; column += 1) {
      group.add(box(0.12, 0.08, 0.03, dark, [-0.36 + column * 0.24, 1.05 - row * 0.14, 0.37]))
    }
  }
  group.add(box(0.4, 0.04, 0.3, dark, [0, 0.9, 0.37]))
  const lamp = statusLamp([0.55, 2.05, 0.2], 0.07)
  group.add(lamp.mesh)
  group.add(cylinder(0.08, 0.08, 0.6, dark, [-0.55, 0.3, 0], 0, 8))
  group.add(cylinder(0.08, 0.08, 0.6, dark, [0.55, 0.3, 0], 0, 8))

  return {
    id,
    kind: 'control_panel',
    group,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [screenMaterial],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

function createPump(id: string): EquipmentVisual {
  const group = new THREE.Group()
  group.name = `equipment:${id}`
  group.userData.equipmentId = id
  const steel = material(COLORS.steel)
  const dark = material(COLORS.darkSteel)

  group.add(box(2.4, 0.2, 1.4, dark, [0, 0.1, 0]))
  group.add(cylinder(0.6, 0.6, 0.7, steel, [-0.4, 0.85, 0], Math.PI / 2, 24))
  group.add(cylinder(0.38, 0.38, 1.2, steel, [0.55, 0.85, 0], Math.PI / 2, 20))
  group.add(pipe(new THREE.Vector3(-0.8, 0.85, 0), new THREE.Vector3(-1.2, 0.85, 0), 0.16, steel))
  group.add(pipe(new THREE.Vector3(0.1, 1.4, 0), new THREE.Vector3(0.1, 2.0, 0), 0.14, steel))

  const rotor = new THREE.Group()
  rotor.position.set(-1.05, 0.85, 0)
  rotor.add(cylinder(0.12, 0.12, 0.08, dark, [0, 0, 0], 0, 10))
  for (let blade = 0; blade < 7; blade += 1) {
    const angle = (blade / 7) * Math.PI * 2
    const mesh = box(0.06, 0.4, 0.1, steel, [0, Math.cos(angle) * 0.2, Math.sin(angle) * 0.2])
    mesh.rotation.x = angle
    rotor.add(mesh)
  }
  group.add(rotor)

  const lamp = statusLamp([0.55, 1.6, 0.3], 0.07)
  group.add(lamp.mesh)
  return {
    id,
    kind: 'pump',
    group,
    rotor,
    beacon: lamp.mesh,
    statusMaterials: [lamp.material],
    heatMaterials: [steel],
    flowMarkers: [],
    basePosition: group.position.clone(),
  }
}

export function createEquipmentVisual(kind: EquipmentKind, id: string): EquipmentVisual {
  switch (kind) {
    case 'motor':
      return createMotor(id)
    case 'reservoir':
      return createReservoir(id)
    case 'pipeline':
      return createPipeline(id)
    case 'valve':
      return createValve(id)
    case 'cooler':
      return createCooler(id)
    case 'control_panel':
      return createControlPanel(id)
    case 'pump':
      return createPump(id)
    default:
      return createCompressor(id)
  }
}

export function disposeEquipmentVisual(visual: EquipmentVisual): void {
  visual.group.traverse((object) => {
    if (object instanceof THREE.Mesh || object instanceof THREE.Points) {
      object.geometry.dispose()
      const materials = Array.isArray(object.material) ? object.material : [object.material]
      for (const material of materials) {
        for (const value of Object.values(material)) {
          if (value instanceof THREE.Texture) value.dispose()
        }
        material.dispose()
      }
    }
  })
  visual.group.removeFromParent()
}

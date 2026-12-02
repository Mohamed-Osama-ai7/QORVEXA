import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { CSS2DObject, CSS2DRenderer } from 'three/examples/jsm/renderers/CSS2DRenderer.js'
import type { OperatingState } from '../model/types'
import {
  clampPixelRatio,
  QUALITY_SETTINGS,
  qualityLabel,
  recommendQuality,
  type QualityLevel,
} from '../model/quality'
import { createFactoryScene, type FactoryScene } from './createFactoryScene'
import { disposeEquipmentVisual } from './createEquipment'
import type {
  CameraPreset,
  SceneCallbacks,
  SceneEquipmentState,
  SceneHandle,
  SceneMetrics,
} from './types'

const DEFAULT_LABELS: Record<string, string> = {
  compressor: 'Compressor stage',
  motor: 'Drive motor',
  reservoir: 'Air reservoir',
  pipeline: 'Supply pipeline',
  valve: 'LPS switch / valve',
  cooler: 'Oil cooler',
  panel: 'Control panel',
}

const STATE_LABELS: Record<OperatingState, string> = {
  running: 'Running',
  idle: 'Idle',
  warning: 'Warning',
  critical: 'Critical',
  offline: 'Offline',
  maintenance: 'Maintenance',
  simulating: 'Simulating',
}

const STATE_COLORS: Record<OperatingState, number> = {
  running: 0x22c55e,
  idle: 0x38bdf8,
  warning: 0xf59e0b,
  critical: 0xef4444,
  offline: 0x64748b,
  maintenance: 0xa78bfa,
  simulating: 0x3b82f6,
}

interface SmoothedVisual {
  driveSpeed: number
  flow: number
  heat: number
  alarm: number
  vibration: number
  pressure: number
  needle: number
}

interface CameraTransition {
  fromPosition: THREE.Vector3
  toPosition: THREE.Vector3
  fromTarget: THREE.Vector3
  toTarget: THREE.Vector3
  elapsed: number
  duration: number
}

export class SceneManager implements SceneHandle {
  private readonly container: HTMLElement
  private readonly callbacks: SceneCallbacks
  private readonly scene = new THREE.Scene()
  private readonly camera: THREE.PerspectiveCamera
  private readonly renderer: THREE.WebGLRenderer
  private readonly labelRenderer: CSS2DRenderer
  private readonly controls: OrbitControls
  private readonly factory: FactoryScene
  private readonly selectionRing: THREE.Mesh
  private readonly raycaster = new THREE.Raycaster()
  private readonly pointer = new THREE.Vector2()
  private readonly labels = new Map<string, CSS2DObject>()
  private readonly states = new Map<string, SceneEquipmentState>()
  private readonly smoothed = new Map<string, SmoothedVisual>()
  private readonly fpsSamples: number[] = []
  private readonly resizeObserver: ResizeObserver | null
  private readonly clock = new THREE.Clock()
  private pointerDown: { x: number; y: number } | null = null
  private quality: QualityLevel = 'high'
  private settings = QUALITY_SETTINGS.high
  private selectedId: string | null = null
  private disposed = false
  private frameCount = 0
  private fpsElapsed = 0
  private flowOffset = 0
  private vibrationTime = 0
  private cameraTransition: CameraTransition | null = null
  private readonly onPointerDownHandler: (event: PointerEvent) => void
  private readonly onPointerUpHandler: (event: PointerEvent) => void
  private readonly onPointerMoveHandler: (event: PointerEvent) => void

  constructor(
    container: HTMLElement,
    callbacks: SceneCallbacks,
    labels: Record<string, string> = DEFAULT_LABELS,
  ) {
    this.container = container
    this.callbacks = callbacks
    this.container.style.position = 'relative'
    this.container.style.overflow = 'hidden'

    this.scene.background = new THREE.Color(0x070d18)
    this.scene.fog = new THREE.Fog(0x070d18, 28, 70)

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      powerPreference: 'high-performance',
    })
    this.renderer.setPixelRatio(clampPixelRatio(globalThis.devicePixelRatio ?? 1, 2))
    this.renderer.setSize(this.container.clientWidth || 800, this.container.clientHeight || 480)
    this.renderer.outputColorSpace = THREE.SRGBColorSpace
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping
    this.renderer.toneMappingExposure = 1.05
    this.renderer.shadowMap.enabled = true
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap
    this.renderer.domElement.style.display = 'block'
    this.renderer.domElement.style.width = '100%'
    this.renderer.domElement.style.height = '100%'
    this.renderer.domElement.setAttribute('aria-label', 'Interactive 3D industrial digital twin scene')
    this.container.appendChild(this.renderer.domElement)

    this.labelRenderer = new CSS2DRenderer()
    this.labelRenderer.setSize(this.container.clientWidth || 800, this.container.clientHeight || 480)
    this.labelRenderer.domElement.style.position = 'absolute'
    this.labelRenderer.domElement.style.inset = '0'
    this.labelRenderer.domElement.style.pointerEvents = 'none'
    this.container.appendChild(this.labelRenderer.domElement)

    this.camera = new THREE.PerspectiveCamera(
      46,
      (this.container.clientWidth || 800) / (this.container.clientHeight || 480),
      0.1,
      200,
    )
    this.camera.position.set(13, 10, 17)

    this.controls = new OrbitControls(this.camera, this.renderer.domElement)
    this.controls.target.set(0, 1.2, 0)
    this.controls.enableDamping = true
    this.controls.dampingFactor = 0.08
    this.controls.minDistance = 4
    this.controls.maxDistance = 44
    this.controls.maxPolarAngle = Math.PI / 2.04
    this.controls.screenSpacePanning = true
    this.controls.update()

    this.addLighting()
    this.factory = createFactoryScene()
    this.scene.add(this.factory.root)

    this.selectionRing = new THREE.Mesh(
      new THREE.RingGeometry(1.5, 1.68, 64),
      new THREE.MeshBasicMaterial({
        color: 0x38bdf8,
        side: THREE.DoubleSide,
        transparent: true,
        opacity: 0.9,
      }),
    )
    this.selectionRing.rotation.x = -Math.PI / 2
    this.selectionRing.position.y = 0.03
    this.selectionRing.visible = false
    this.scene.add(this.selectionRing)

    for (const [id, anchor] of this.factory.labelAnchors) {
      this.addLabel(id, labels[id] ?? DEFAULT_LABELS[id] ?? id, anchor)
    }

    this.onPointerDownHandler = (event) => this.handlePointerDown(event)
    this.onPointerUpHandler = (event) => this.handlePointerUp(event)
    this.onPointerMoveHandler = (event) => this.handlePointerMove(event)
    this.renderer.domElement.addEventListener('pointerdown', this.onPointerDownHandler)
    this.renderer.domElement.addEventListener('pointerup', this.onPointerUpHandler)
    this.renderer.domElement.addEventListener('pointermove', this.onPointerMoveHandler)

    this.resizeObserver =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => this.resize())
    this.resizeObserver?.observe(this.container)

    this.renderer.setAnimationLoop(() => this.animate())
    this.callbacks.onReady()
  }

  setStates(states: SceneEquipmentState[]): void {
    this.states.clear()
    for (const state of states) this.states.set(state.id, state)
    for (const [id, state] of this.states) {
      const label = this.labels.get(id)
      if (!label) continue
      const element = label.element
      element.textContent = `${DEFAULT_LABELS[id] ?? id} · ${STATE_LABELS[state.operatingState]}`
      element.style.borderColor = colorToCss(STATE_COLORS[state.operatingState])
      element.style.color = colorToCss(STATE_COLORS[state.operatingState])
    }
  }

  select(equipmentId: string | null): void {
    this.selectedId = equipmentId
    const visual = equipmentId ? this.factory.equipment.get(equipmentId) : undefined
    if (!visual) {
      this.selectionRing.visible = false
      return
    }
    this.selectionRing.visible = true
    this.selectionRing.position.set(visual.basePosition.x, 0.03, visual.basePosition.z)
    const radius = selectionRadius(visual.kind)
    this.selectionRing.scale.setScalar(radius)
  }

  focus(equipmentId: string | null): void {
    if (equipmentId === null) {
      this.transitionCamera(new THREE.Vector3(13, 10, 17), new THREE.Vector3(0, 1.2, 0))
      return
    }
    const visual = this.factory.equipment.get(equipmentId)
    if (!visual) {
      this.transitionCamera(new THREE.Vector3(13, 10, 17), new THREE.Vector3(0, 1.2, 0))
      return
    }
    const base = visual.basePosition
    const target = new THREE.Vector3(base.x, base.y + 1.2, base.z)
    const position = focusPosition(visual.kind, base)
    this.transitionCamera(position, target)
  }

  setCameraPreset(preset: CameraPreset): void {
    switch (preset) {
      case 'compressor':
        this.focus('compressor')
        break
      case 'reservoir':
        this.focus('reservoir')
        break
      case 'pipeline':
        this.focus('pipeline')
        break
      case 'panel':
        this.focus('panel')
        break
      default:
        this.focus(null)
    }
  }

  setQuality(level: QualityLevel): void {
    this.quality = level
    this.settings = QUALITY_SETTINGS[level]
    this.renderer.setPixelRatio(
      clampPixelRatio(globalThis.devicePixelRatio ?? 1, this.settings.maxPixelRatio),
    )
    this.renderer.shadowMap.enabled = this.settings.shadows
    this.resize()
  }

  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.renderer.setAnimationLoop(null)
    this.resizeObserver?.disconnect()
    this.renderer.domElement.removeEventListener('pointerdown', this.onPointerDownHandler)
    this.renderer.domElement.removeEventListener('pointerup', this.onPointerUpHandler)
    this.renderer.domElement.removeEventListener('pointermove', this.onPointerMoveHandler)
    this.controls.dispose()

    for (const visual of this.factory.equipment.values()) {
      disposeEquipmentVisual(visual)
    }
    disposeObject(this.selectionRing)
    this.selectionRing.geometry.dispose()
    const ringMaterial = this.selectionRing.material
    if (Array.isArray(ringMaterial)) {
      for (const material of ringMaterial) material.dispose()
    } else {
      ringMaterial.dispose()
    }
    disposeObject(this.factory.root)
    this.scene.clear()
    this.renderer.dispose()
    this.renderer.forceContextLoss()
    this.renderer.domElement.remove()
    this.labelRenderer.domElement.remove()
    for (const label of this.labels.values()) label.element.remove()
  }

  private addLighting(): void {
    const ambient = new THREE.AmbientLight(0x93c5fd, 0.28)
    this.scene.add(ambient)

    const hemisphere = new THREE.HemisphereLight(0xbfdbfe, 0x0f172a, 0.85)
    this.scene.add(hemisphere)

    const key = new THREE.DirectionalLight(0xffffff, 2.1)
    key.position.set(9, 15, 10)
    key.castShadow = true
    key.shadow.mapSize.set(2048, 2048)
    key.shadow.camera.left = -16
    key.shadow.camera.right = 16
    key.shadow.camera.top = 14
    key.shadow.camera.bottom = -12
    key.shadow.camera.near = 1
    key.shadow.camera.far = 45
    key.shadow.bias = -0.0005
    this.scene.add(key)

    const fill = new THREE.DirectionalLight(0x38bdf8, 0.45)
    fill.position.set(-10, 6, -8)
    this.scene.add(fill)

    const warm = new THREE.PointLight(0xf59e0b, 12, 18, 2)
    warm.position.set(4, 3.5, 4)
    this.scene.add(warm)
  }

  private addLabel(id: string, text: string, anchor: THREE.Vector3): void {
    const element = document.createElement('div')
    element.textContent = `${text} · Offline`
    element.style.cssText = [
      'pointer-events:none',
      'white-space:nowrap',
      'border:1px solid #1f2a40',
      'border-radius:4px',
      'background:rgba(11,18,32,0.82)',
      'padding:2px 6px',
      'font:10px/1.4 ui-monospace,Consolas,monospace',
      'color:#8a96ad',
      'letter-spacing:0.02em',
      'backdrop-filter:blur(4px)',
    ].join(';')
    const label = new CSS2DObject(element)
    label.position.copy(anchor)
    this.scene.add(label)
    this.labels.set(id, label)
  }

  private animate(): void {
    if (this.disposed) return
    const delta = Math.min(this.clock.getDelta(), 0.1)
    this.controls.update()
    this.updateCameraTransition(delta)
    this.updateEquipment(delta)
    this.renderer.render(this.scene, this.camera)
    this.labelRenderer.render(this.scene, this.camera)
    this.updateMetrics(delta)
  }

  private updateCameraTransition(delta: number): void {
    const transition = this.cameraTransition
    if (!transition) return
    transition.elapsed = Math.min(transition.duration, transition.elapsed + delta)
    const t = easeInOut(transition.elapsed / transition.duration)
    this.camera.position.lerpVectors(transition.fromPosition, transition.toPosition, t)
    this.controls.target.lerpVectors(transition.fromTarget, transition.toTarget, t)
    this.controls.update()
    if (transition.elapsed >= transition.duration) this.cameraTransition = null
  }

  private updateEquipment(delta: number): void {
    this.flowOffset += delta * 2.2
    this.vibrationTime += delta * 18

    for (const [id, visual] of this.factory.equipment) {
      const state = this.states.get(id)
      const target = state?.visual
      const current = this.smoothed.get(id) ?? {
        driveSpeed: 0,
        flow: 0,
        heat: 0,
        alarm: 0,
        vibration: 0,
        pressure: 0,
        needle: 0,
      }

      const next: SmoothedVisual = {
        driveSpeed: smooth(current.driveSpeed, target?.driveSpeed ?? 0, delta, 4),
        flow: smooth(current.flow, target?.flow ?? 0, delta, 3),
        heat: smooth(current.heat, target?.heat ?? 0, delta, 2.5),
        alarm: smooth(current.alarm, target?.alarm ?? 0, delta, 5),
        vibration: smooth(current.vibration, target?.vibration ?? 0, delta, 4),
        pressure: smooth(current.pressure, target?.pressureBar ?? 0, delta, 3),
        needle: smooth(current.needle, target?.pressureBar ?? 0, delta, 3),
      }
      this.smoothed.set(id, next)

      if (visual.rotor) {
        const speed = next.driveSpeed
        if (visual.kind === 'valve') {
          visual.rotor.rotation.y += delta * speed * 1.8
        } else {
          visual.rotor.rotation.x += delta * speed * 16
        }
      }

      if (visual.gaugeNeedle) {
        const normalized = THREE.MathUtils.clamp(next.needle / 12, 0, 1)
        visual.gaugeNeedle.rotation.z = -Math.PI / 2 + normalized * Math.PI
      }

      const stateColor = STATE_COLORS[state?.operatingState ?? 'offline']
      for (const material of visual.statusMaterials) {
        material.color.setHex(stateColor)
        material.emissive.setHex(stateColor)
        material.emissiveIntensity = 0.6 + next.alarm * 2.2
      }
      if (visual.lowDetailMaterial) {
        visual.lowDetailMaterial.emissive.setHex(stateColor)
        visual.lowDetailMaterial.emissiveIntensity = 0.05 + next.alarm * 0.25
      }
      for (const material of visual.heatMaterials) {
        material.emissive.setHex(next.heat > 0.55 ? 0xef4444 : 0xf59e0b)
        material.emissiveIntensity = next.heat * 0.55
      }

      if (visual.beacon) {
        const pulse = 0.55 + 0.45 * Math.sin(this.vibrationTime * 0.8)
        const beaconMaterial = visual.beacon.material
        if (beaconMaterial instanceof THREE.MeshStandardMaterial) {
          beaconMaterial.emissiveIntensity = 0.3 + next.alarm * 3 * pulse
        }
      }

      for (const marker of visual.flowMarkers) {
        const index = Number(marker.userData.flowIndex ?? 0)
        const offset = (this.flowOffset * (0.4 + next.flow) + index * 1.02) % 7.2
        marker.position.x = -3.4 + offset
        marker.position.y = 1.35
        marker.position.z = 0
        const markerMaterial = marker.material
        if (markerMaterial instanceof THREE.MeshBasicMaterial) {
          markerMaterial.opacity = next.flow > 0.04 ? 0.25 + next.flow * 0.7 : 0
        }
        marker.visible = next.flow > 0.04
      }

      if (visual.lod) {
        const base = visual.basePosition
        const wobble = next.vibration * 0.025
        visual.lod.position.x = base.x + Math.sin(this.vibrationTime * 2.4 + id.length) * wobble
        visual.lod.position.z = base.z + Math.cos(this.vibrationTime * 2.1 + id.length) * wobble
      }
    }

    const selected = this.selectedId ? this.factory.equipment.get(this.selectedId) : undefined
    if (selected) {
      this.selectionRing.position.set(selected.basePosition.x, 0.03, selected.basePosition.z)
      const material = this.selectionRing.material
      if (material instanceof THREE.MeshBasicMaterial) {
        material.opacity = 0.55 + 0.35 * Math.sin(this.vibrationTime * 0.35)
      }
    }
  }

  private updateMetrics(delta: number): void {
    this.frameCount += 1
    this.fpsElapsed += delta
    if (this.fpsElapsed < 0.5) return
    const fps = this.frameCount / this.fpsElapsed
    this.fpsSamples.push(fps)
    if (this.fpsSamples.length > 30) this.fpsSamples.shift()
    const recommended = recommendQuality(this.fpsSamples, this.quality)
    if (recommended !== this.quality) this.setQuality(recommended)

    const metrics: SceneMetrics = {
      fps: Math.round(fps),
      drawCalls: this.renderer.info.render.calls,
      triangles: this.renderer.info.render.triangles,
      geometries: this.renderer.info.memory.geometries,
      textures: this.renderer.info.memory.textures,
      programs: this.renderer.info.programs?.length ?? 0,
    }
    this.callbacks.onMetrics(metrics)
    this.frameCount = 0
    this.fpsElapsed = 0
  }

  private transitionCamera(position: THREE.Vector3, target: THREE.Vector3): void {
    this.cameraTransition = {
      fromPosition: this.camera.position.clone(),
      toPosition: position,
      fromTarget: this.controls.target.clone(),
      toTarget: target,
      elapsed: 0,
      duration: 0.85,
    }
  }

  private handlePointerDown(event: PointerEvent): void {
    this.pointerDown = { x: event.clientX, y: event.clientY }
  }

  private handlePointerUp(event: PointerEvent): void {
    const start = this.pointerDown
    this.pointerDown = null
    if (!start) return
    const moved = Math.hypot(event.clientX - start.x, event.clientY - start.y)
    if (moved > 6) return
    const hit = this.pick(event)
    this.callbacks.onSelect(hit)
  }

  private handlePointerMove(event: PointerEvent): void {
    const hit = this.pick(event)
    this.renderer.domElement.style.cursor = hit ? 'pointer' : 'grab'
  }

  private pick(event: PointerEvent): string | null {
    const rect = this.renderer.domElement.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return null
    this.pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1
    this.pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1
    this.raycaster.setFromCamera(this.pointer, this.camera)
    const intersections = this.raycaster.intersectObjects(this.factory.packageGroup.children, true)
    for (const intersection of intersections) {
      const equipmentId = findEquipmentId(intersection.object)
      if (equipmentId) return equipmentId
    }
    return null
  }

  private resize(): void {
    const width = this.container.clientWidth
    const height = this.container.clientHeight
    if (width <= 0 || height <= 0) return
    this.camera.aspect = width / height
    this.camera.updateProjectionMatrix()
    this.renderer.setSize(width, height)
    this.labelRenderer.setSize(width, height)
  }
}

function findEquipmentId(object: THREE.Object3D): string | null {
  let current: THREE.Object3D | null = object
  while (current) {
    const id = current.userData.equipmentId
    if (typeof id === 'string') return id
    current = current.parent
  }
  return null
}

function focusPosition(kind: string, base: THREE.Vector3): THREE.Vector3 {
  if (kind === 'reservoir') return new THREE.Vector3(base.x + 7, 5.5, base.z + 8)
  if (kind === 'pipeline') return new THREE.Vector3(0, 5.5, 11)
  if (kind === 'motor') return new THREE.Vector3(base.x - 5, 4, base.z + 7)
  if (kind === 'control_panel') return new THREE.Vector3(base.x - 3, 4, base.z + 6)
  return new THREE.Vector3(base.x - 6, 5, base.z + 8)
}

function selectionRadius(kind: string): number {
  if (kind === 'pipeline') return 2.6
  if (kind === 'reservoir') return 1.45
  if (kind === 'compressor') return 2.3
  if (kind === 'control_panel') return 1.1
  return 1.0
}

function smooth(current: number, target: number, delta: number, rate: number): number {
  return current + (target - current) * Math.min(1, delta * rate)
}

function easeInOut(t: number): number {
  const clamped = Math.max(0, Math.min(1, t))
  return clamped < 0.5 ? 2 * clamped * clamped : 1 - (-2 * clamped + 2) ** 2 / 2
}

function colorToCss(color: number): string {
  return `#${color.toString(16).padStart(6, '0')}`
}

function disposeObject(root: THREE.Object3D): void {
  root.traverse((object) => {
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
}

export function describeSceneQuality(level: QualityLevel): string {
  return qualityLabel(level)
}

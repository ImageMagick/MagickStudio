// Copyright @ 1999 ImageMagick Studio LLC, a non-profit organization
// dedicated to making software imaging solutions freely available.

import type { MagickFormat } from '@imagemagick/magick-wasm'

export type PaintType = 'None' | 'Color' | 'Matte'

export interface PaintOptions {
    x: number
    y: number
    fuzz: string
    method: string
    type: PaintType
    fill: string
    border: string
}

export type ResizeAlgorithm =
    | 'resize'
    | 'adaptive resize'
    | 'double size'
    | 'extent'
    | 'half size'
    | 'liquid rescale'
    | 'resample'
    | 'sample'
    | 'scale'
    | 'thumbnail'

export interface ResizeOptions {
    geometry: string
    algorithm: ResizeAlgorithm
    filter: string
    support: string
    blur: string
    gravity: string
    background: string
}

export interface DownloadOptions {
    format: string
    quality: number
}

export type WorkerRequest =
    | { id: number, type: 'initialize' }
    | { id: number, type: 'load', data: Uint8Array, name: string }
    | { id: number, type: 'pixel', x: number, y: number }
    | { id: number, type: 'paint', options: PaintOptions }
    | { id: number, type: 'resize', options: ResizeOptions }
    | { id: number, type: 'identify' }
    | { id: number, type: 'download', options: DownloadOptions }

export interface ImageView {
    data: Uint8Array
    mimeType: string
    width: number
    height: number
    title: string
    format: MagickFormat
    quality: number
}

export interface InitializeResult {
    version: string
    delegates: string
    paintMethods: string[]
    formats: string[]
}

export interface IdentifyResult {
    fileName: string
    text: string
}

export interface DownloadResult {
    data: Uint8Array
    fileName: string
    mimeType: string
}

export type WorkerResponse =
    | { id: number, ok: true, result: unknown }
    | { id: number, ok: false, error: string }

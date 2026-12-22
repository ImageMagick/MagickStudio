// Copyright @ 1999 ImageMagick Studio LLC, a non-profit organization
// dedicated to making software imaging solutions freely available.

import wasmUrl from '@imagemagick/magick-wasm/x64/magick.wasm?url'
import {
    CompositeOperator,
    FilterType,
    Gravity,
    DrawableBorderColor,
    DrawableColor,
    DrawableFillColor,
    initializeImageMagickx64,
    Magick,
    MagickColor,
    MagickFormat,
    MagickGeometry,
    MagickImageCollection,
    PaintMethod,
    Percentage,
    Quantum,
    type IMagickImage,
    type IMagickImageCollection,
} from '@imagemagick/magick-wasm'

import type { DownloadOptions, DownloadResult, IdentifyResult, ImageView, InitializeResult, PaintOptions, ResizeOptions, WorkerRequest, WorkerResponse } from './messages'

interface StudioImage {
    images: IMagickImageCollection
    name: string
    format: MagickFormat
}

let current: StudioImage | undefined

const paintMethods = Object.keys(PaintMethod).filter(name => name !== 'Undefined') as (keyof typeof PaintMethod)[]

function requireImage(): StudioImage {
    if (current === undefined)
        throw new Error('Please upload an image first.')
    return current
}

function baseName(fileName: string): string {
    const name = fileName.split(/[\\/]/).pop() ?? fileName
    const dot = name.lastIndexOf('.')
    return dot > 0 ? name.substring(0, dot) : name
}

function formatInfo(format: MagickFormat) {
    return Magick.supportedFormats.find(info => info.format === format)
}

async function initialize(): Promise<InitializeResult> {
    await initializeImageMagickx64(new URL(wasmUrl, self.location.href))
    const formats = [...new Set(Magick.supportedFormats
        .filter(info => info.supportsWriting)
        .map(info => info.format))]
        .sort((left, right) => left.localeCompare(right))
    return {
        version: Magick.imageMagickVersion,
        delegates: Magick.delegates,
        paintMethods,
        formats,
    }
}

function load(data: Uint8Array, fileName: string): ImageView {
    const images = MagickImageCollection.create()
    try {
        images.read(data)
        if (images.length === 0)
            throw new Error('Unable to read image.')
    } catch (error) {
        images.dispose()
        throw error
    }

    current?.images.dispose()
    current = {
        images,
        name: baseName(fileName) || 'image',
        format: images[0].format,
    }
    return view()
}

function view(): ImageView {
    const { images, name, format } = requireImage()
    const title = `${name}.${format.toLowerCase()}  ${images[0].width}x${images[0].height}`
    return images.clone(coalesced => {
        coalesced.coalesce()
        const animated = coalesced.length > 1
        const outputFormat = animated ? MagickFormat.Gif : MagickFormat.Png
        const width = coalesced[0].width
        const height = coalesced[0].height
        const data = animated
            ? coalesced.write(outputFormat, bytes => bytes.slice())
            : coalesced[0].write(outputFormat, bytes => bytes.slice())
        return {
            data,
            mimeType: animated ? 'image/gif' : 'image/png',
            width,
            height,
            title,
            format: images[0].format,
            quality: images[0].quality,
        }
    })
}

function pixel(x: number, y: number): string {
    const { images } = requireImage()
    return images.clone(coalesced => {
        coalesced.coalesce()
        const image = coalesced[0]
        if (x < 0 || y < 0 || x >= image.width || y >= image.height)
            throw new Error('The selected position is outside of the image.')
        const name = image.formatExpression(`%[pixel:p{${x},${y}}]`) ?? ''
        const hex = image.formatExpression(`%[hex:p{${x},${y}}]`) ?? ''
        return `${x},${y}: ${name}  #${hex}`
    })
}

function parseFuzz(value: string): Percentage | undefined {
    const text = value.trim()
    if (text === '')
        return undefined
    const amount = parseFloat(text)
    if (isNaN(amount) || amount < 0)
        throw new Error(`Invalid fuzz value: ${value}`)
    return text.endsWith('%') ? new Percentage(amount) : new Percentage(100 * amount / Quantum.max)
}

function parseColor(value: string): MagickColor {
    return new MagickColor(value.trim() === '' ? 'none' : value.trim())
}

function paintImage(image: IMagickImage, options: PaintOptions, fuzz: Percentage | undefined, method: PaintMethod) {
    const x = options.x - image.page.x
    const y = options.y - image.page.y
    if (fuzz !== undefined)
        image.colorFuzz = fuzz
    const border = new DrawableBorderColor(parseColor(options.border))
    if (options.type === 'Color') {
        image.draw(new DrawableFillColor(parseColor(options.fill)), border, new DrawableColor(x, y, method))
        return
    }

    // Matte only changes the alpha channel, so the region is painted transparent on a copy first.
    image.hasAlpha = true
    image.clone(mask => {
        mask.draw(new DrawableFillColor(new MagickColor('none')), border, new DrawableColor(x, y, method))
        image.composite(mask, CompositeOperator.CopyAlpha)
    })
}

function paint(options: PaintOptions): ImageView {
    const { images } = requireImage()
    if (options.type !== 'None') {
        const method = PaintMethod[options.method as keyof typeof PaintMethod]
        if (method === undefined || method === PaintMethod.Undefined)
            throw new Error(`Invalid paint method: ${options.method}`)
        const fuzz = parseFuzz(options.fuzz)
        for (const image of images)
            paintImage(image, options, fuzz, method)
    }
    return view()
}

function resize(options: ResizeOptions): ImageView {
    const { images } = requireImage()
    const geometryText = options.geometry.trim()
    const geometry = geometryText === '' ? undefined : new MagickGeometry(geometryText)
    const needsGeometry = options.algorithm !== 'double size' && options.algorithm !== 'half size'
    if (needsGeometry && geometry === undefined)
        throw new Error('Please enter an image size.')
    const requireGeometry = () => {
        if (geometry === undefined)
            throw new Error('Please enter an image size.')
        if (geometry.width < 0 || geometry.height < 0 || (geometry.width === 0 && geometry.height === 0))
            throw new Error(`Invalid image size: ${geometryText}`)
        return geometry
    }

    let filter: FilterType = FilterType.Mitchell
    if (options.algorithm === 'resize' || options.algorithm === 'resample') {
        const selectedFilter = FilterType[options.filter as keyof typeof FilterType]
        if (selectedFilter === undefined || typeof selectedFilter !== 'number' || selectedFilter === FilterType.Undefined)
            throw new Error(`Invalid resize filter: ${options.filter}`)
        filter = selectedFilter
    }

    let support = 0
    let blur = 1
    if (options.algorithm === 'resize') {
        support = Number(options.support)
        blur = Number(options.blur)
        if (!Number.isFinite(support) || support < 0)
            throw new Error(`Invalid filter support: ${options.support}`)
        if (!Number.isFinite(blur) || blur <= 0)
            throw new Error(`Invalid filter blur: ${options.blur}`)
    }

    let gravity: Gravity = Gravity.Center
    let background = new MagickColor('none')
    if (options.algorithm === 'extent') {
        const selectedGravity = Gravity[options.gravity as keyof typeof Gravity]
        if (selectedGravity === undefined || typeof selectedGravity !== 'number' || selectedGravity === Gravity.Undefined)
            throw new Error(`Invalid gravity: ${options.gravity}`)
        gravity = selectedGravity
        background = parseColor(options.background)
    }
    for (const image of images) {
        switch (options.algorithm) {
            case 'resize':
                image.settings.setDefine('filter:support', support.toString())
                image.settings.setDefine('filter:blur', blur.toString())
                image.resize(requireGeometry(), filter)
                break
            case 'adaptive resize':
                image.adaptiveResize(requireGeometry())
                break
            case 'double size':
                image.magnify()
                break
            case 'extent':
                image.extent(requireGeometry(), gravity, background)
                break
            case 'half size':
                image.minify()
                break
            case 'liquid rescale':
                image.liquidRescale(requireGeometry())
                break
            case 'resample': {
                const density = requireGeometry()
                if (density.isPercentage || density.width === 0)
                    throw new Error(`Resample size must be a positive resolution: ${geometryText}`)
                const densityX = density.width
                const densityY = density.height || densityX
                image.resample(densityX, densityY, filter)
                break
            }
            case 'sample':
                image.sample(requireGeometry())
                break
            case 'scale':
                image.scale(requireGeometry())
                break
            case 'thumbnail':
                image.thumbnail(requireGeometry())
                break
            default:
                throw new Error(`Invalid resize algorithm: ${options.algorithm}`)
        }
    }
    return view()
}

function identify(): IdentifyResult {
    const { images, name, format } = requireImage()
    const fileName = `${name}.${format.toLowerCase()}`
    const text = images.clone(verboseImages => {
        for (const image of verboseImages)
            image.settings.verbose = true
        return verboseImages.write(MagickFormat.Info, data => new TextDecoder().decode(data))
    })
    return { fileName, text }
}

function download(options: DownloadOptions): DownloadResult {
    const { images, name } = requireImage()
    const outputFormat = MagickFormat[options.format as keyof typeof MagickFormat] as MagickFormat | undefined
    if (outputFormat === undefined || !formatInfo(outputFormat)?.supportsWriting)
        throw new Error(`Unsupported output format: ${options.format}`)
    if (!Number.isInteger(options.quality) || options.quality < 1 || options.quality > 100)
        throw new Error(`Invalid quality: ${options.quality}`)
    const outputInfo = formatInfo(outputFormat)
    return images.clone(cloned => {
        for (const image of cloned) {
            image.format = outputFormat
            image.quality = options.quality
        }
        const data = cloned.length > 1 && outputInfo?.supportsMultipleFrames
            ? cloned.write(outputFormat, bytes => bytes.slice())
            : cloned[0].write(outputFormat, bytes => bytes.slice())
        const extension = outputFormat === MagickFormat.Jpeg || outputFormat === MagickFormat.Jpg
            ? 'jpg'
            : outputFormat.toLowerCase()
        return {
            data,
            fileName: `${name}.${extension}`,
            mimeType: outputInfo?.mimeType ?? 'application/octet-stream',
        }
    })
}

async function handle(request: WorkerRequest): Promise<unknown> {
    switch (request.type) {
        case 'initialize':
            return initialize()
        case 'load':
            return load(request.data, request.name)
        case 'pixel':
            return pixel(request.x, request.y)
        case 'paint':
            return paint(request.options)
        case 'resize':
            return resize(request.options)
        case 'identify':
            return identify()
        case 'download':
            return download(request.options)
    }
}

function errorMessage(error: unknown): string {
    if (error instanceof Error)
        return error.message
    return String(error)
}

self.onmessage = async (event: MessageEvent<WorkerRequest>) => {
    const { id } = event.data
    let response: WorkerResponse
    try {
        response = { id, ok: true, result: await handle(event.data) }
    } catch (error) {
        response = { id, ok: false, error: errorMessage(error) }
    }

    const result = response.ok ? response.result as { data?: Uint8Array } | undefined : undefined
    const transfer = result?.data instanceof Uint8Array ? [result.data.buffer] : []
    self.postMessage(response, { transfer })
}

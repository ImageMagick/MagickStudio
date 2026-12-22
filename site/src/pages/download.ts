// Copyright @ 1999 ImageMagick Studio LLC, a non-profit organization
// dedicated to making software imaging solutions freely available.

import type { DownloadOptions } from '../messages'
import { studio } from '../studio'
import { busy, escapeHtml, help, showStatus } from '../ui'

export async function renderDownload(container: HTMLElement) {
    const image = studio.current
    if (image === undefined) {
        location.replace('#/upload')
        return
    }

    const { formats } = await studio.initialize()
    const selectedFormat = formats.find(format => format === image.format) ?? formats.find(format => format === 'PNG') ?? formats[0]
    container.innerHTML = `
<p class="lead">Select an ${help('Download', 'output')} format and quality. Press <code>download</code> to convert and save the completed image.</p>
<form id="downloadForm">
<fieldset>
<legend>Download Properties</legend>
<table class="table table-sm table-hover table-striped">
<tr><th>${help('Format', 'Format')}</th><th>${help('Quality', 'Quality')}</th></tr>
<tr>
<td>
<input class="form-control mb-2" type="search" id="formatFilter" placeholder="Filter formats" aria-label="Filter formats">
<select class="form-select" id="format" size="8" aria-label="Output format">${formats.map(format => `
<option value="${escapeHtml(format)}"${format === selectedFormat ? ' selected' : ''}>${escapeHtml(format)}</option>`).join('')}
</select>
</td>
<td><input class="form-control" type="number" id="quality" min="1" max="100" value="${image.quality > 0 ? image.quality : 90}" aria-label="Quality"></td>
</tr>
</table>
</fieldset>
<br>
Press to <button class="btn btn-primary" type="submit">download</button> your image.
</form>
<br> <br>`

    const formatFilter = container.querySelector('#formatFilter') as HTMLInputElement
    const formatSelect = container.querySelector('#format') as HTMLSelectElement
    const quality = container.querySelector('#quality') as HTMLInputElement
    formatFilter.addEventListener('input', () => {
        const needle = formatFilter.value.trim().toLowerCase()
        for (const option of formatSelect.options)
            option.hidden = !option.value.toLowerCase().includes(needle)
        if (formatSelect.selectedOptions.length > 0 && formatSelect.selectedOptions[0].hidden) {
            const visible = [...formatSelect.options].find(option => !option.hidden)
            if (visible !== undefined)
                visible.selected = true
        }
    })

    container.querySelector('#downloadForm')?.addEventListener('submit', event => {
        event.preventDefault()
        const format = formatSelect.value
        const qualityValue = Number(quality.value)
        if (format === '') {
            showStatus('Please select an output format.')
            return
        }
        if (!Number.isInteger(qualityValue) || qualityValue < 1 || qualityValue > 100) {
            showStatus(`Invalid quality: ${quality.value}`)
            return
        }
        const options: DownloadOptions = { format, quality: qualityValue }
        void busy('Preparing your download…', () => studio.download(options))
    })
}

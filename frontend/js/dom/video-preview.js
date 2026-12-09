export function isVideoFile(path) {
    return /\.(mp4|webm|mov|m4v|ogv)$/i.test(path);
}

export function mountVideoPreview(container, url, name) {
    const wrap = document.createElement('div');
    wrap.className = 'file-video-preview';
    const video = document.createElement('video');
    video.controls = true;
    video.playsInline = true;
    video.preload = 'metadata';
    video.setAttribute('aria-label', name);
    video.addEventListener('error', () => {
        const message = document.createElement('p');
        message.textContent = '无法播放此视频。';
        const link = document.createElement('a');
        link.textContent = '下载原文件';
        link.href = url;
        link.download = name;
        message.append(link);
        wrap.append(message);
    }, {once: true});
    wrap.append(video);
    container.replaceChildren(wrap);
    video.src = url;
}

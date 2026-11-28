//! wgpu rendering: instanced particles (two blend modes) and the title.

use std::ptr::NonNull;

use bytemuck::{Pod, Zeroable};
use raw_window_handle::{RawDisplayHandle, RawWindowHandle, WaylandDisplayHandle, WaylandWindowHandle};

use crate::title::{TitleImage, SDF_MIN, SDF_RANGE};

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Shape {
    Rect = 0,
    Circle = 1,
    Streak = 2,
    Soft = 3,
    Sparkle = 4,
    Star5 = 5,
    Ribbon = 6,
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct Instance {
    pos: [f32; 2],
    half_size: [f32; 2],
    rot_shape: [f32; 2],
    color: [f32; 4],
}

impl Instance {
    #[allow(clippy::too_many_arguments)]
    pub fn new(x: f32, y: f32, hw: f32, hh: f32, rot: f32, shape: Shape, rgb: [f32; 3], alpha: f32) -> Self {
        Instance {
            pos: [x, y],
            half_size: [hw, hh],
            rot_shape: [rot, shape as u32 as f32],
            color: [rgb[0], rgb[1], rgb[2], alpha.clamp(0.0, 1.0)],
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
struct Globals {
    screen: [f32; 2],
    time: f32,
    fade: f32,
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct TitleParams {
    a: [f32; 4],
    b: [f32; 4],
    c: [f32; 4],
    d: [f32; 4],
}

/// How the title is placed this frame.
pub struct TitlePose {
    pub cx: f32,
    pub cy: f32,
    pub rotation: f32,
    pub scale: f32,
    pub alpha: f32,
}

struct TitleGpu {
    bind_group: wgpu::BindGroup,
    params: wgpu::Buffer,
    half: [f32; 2],
    ink: [f32; 2],
}

pub struct Renderer {
    surface: wgpu::Surface<'static>,
    device: wgpu::Device,
    queue: wgpu::Queue,
    config: wgpu::SurfaceConfiguration,
    globals: wgpu::Buffer,
    globals_group: wgpu::BindGroup,
    additive: wgpu::RenderPipeline,
    normal: wgpu::RenderPipeline,
    title_pipeline: wgpu::RenderPipeline,
    title_layout: wgpu::BindGroupLayout,
    title: Option<TitleGpu>,
    instances: wgpu::Buffer,
    capacity: usize,
}

impl Renderer {
    /// # Safety
    /// `display` and `surface` must be live Wayland objects that outlive the renderer.
    pub unsafe fn new(display: NonNull<std::ffi::c_void>, surface: NonNull<std::ffi::c_void>, width: u32, height: u32) -> Result<Self, String> {
        // Vulkan only: GL on Wayland needs more plumbing, and without
        // Vulkan the caller falls back to the Python version anyway.
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor {
            backends: wgpu::Backends::VULKAN,
            ..wgpu::InstanceDescriptor::new_without_display_handle()
        });

        let target = wgpu::SurfaceTargetUnsafe::RawHandle {
            raw_display_handle: Some(RawDisplayHandle::Wayland(WaylandDisplayHandle::new(display))),
            raw_window_handle: RawWindowHandle::Wayland(WaylandWindowHandle::new(surface)),
        };
        let surface = instance.create_surface_unsafe(target).map_err(|e| format!("surface: {e}"))?;

        // The integrated GPU drives the screen: use it (low power), not a
        // discrete card that would have to copy every frame across.
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::LowPower,
            compatible_surface: Some(&surface),
            force_fallback_adapter: false,
            apply_limit_buckets: false,
        }))
        .map_err(|e| format!("no GPU adapter: {e}"))?;

        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            label: Some("kinesis-confetti"),
            required_limits: wgpu::Limits::downlevel_webgl2_defaults().using_resolution(adapter.limits()),
            ..Default::default()
        }))
        .map_err(|e| format!("device: {e}"))?;

        let caps = surface.get_capabilities(&adapter);
        let format = caps
            .formats
            .iter()
            .copied()
            .find(|f| !f.is_srgb())
            .unwrap_or(caps.formats[0]);
        let alpha_mode = [wgpu::CompositeAlphaMode::PreMultiplied, wgpu::CompositeAlphaMode::Inherit]
            .into_iter()
            .find(|m| caps.alpha_modes.contains(m))
            .unwrap_or(caps.alpha_modes[0]);
        let present_mode = if caps.present_modes.contains(&wgpu::PresentMode::Mailbox) {
            wgpu::PresentMode::Mailbox
        } else {
            wgpu::PresentMode::Fifo
        };
        let config = wgpu::SurfaceConfiguration {
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
            format,
            color_space: wgpu::SurfaceColorSpace::Auto,
            width: width.max(1),
            height: height.max(1),
            present_mode,
            desired_maximum_frame_latency: 2,
            alpha_mode,
            view_formats: vec![],
        };
        surface.configure(&device, &config);

        let shader = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("confetti"),
            source: wgpu::ShaderSource::Wgsl(include_str!("shader.wgsl").into()),
        });

        let globals = device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("globals"),
            size: std::mem::size_of::<Globals>() as u64,
            usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let globals_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("globals"),
            entries: &[wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    has_dynamic_offset: false,
                    min_binding_size: None,
                },
                count: None,
            }],
        });
        let globals_group = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("globals"),
            layout: &globals_layout,
            entries: &[wgpu::BindGroupEntry { binding: 0, resource: globals.as_entire_binding() }],
        });

        let title_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("title"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: None,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Texture {
                        sample_type: wgpu::TextureSampleType::Float { filterable: true },
                        view_dimension: wgpu::TextureViewDimension::D2,
                        multisampled: false,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 2,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                    count: None,
                },
            ],
        });

        let particle_layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("particles"),
            bind_group_layouts: &[Some(&globals_layout)],
            ..Default::default()
        });
        let title_pipeline_layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("title"),
            bind_group_layouts: &[Some(&globals_layout), Some(&title_layout)],
            ..Default::default()
        });

        let instance_layout = wgpu::VertexBufferLayout {
            array_stride: std::mem::size_of::<Instance>() as u64,
            step_mode: wgpu::VertexStepMode::Instance,
            attributes: &wgpu::vertex_attr_array![0 => Float32x2, 1 => Float32x2, 2 => Float32x2, 3 => Float32x4],
        };

        let premultiplied_over = wgpu::BlendState::PREMULTIPLIED_ALPHA_BLENDING;
        // Light adds up: overlapping sparks get brighter, like real fireworks.
        let additive = wgpu::BlendState {
            color: wgpu::BlendComponent {
                src_factor: wgpu::BlendFactor::One,
                dst_factor: wgpu::BlendFactor::One,
                operation: wgpu::BlendOperation::Add,
            },
            alpha: wgpu::BlendComponent {
                src_factor: wgpu::BlendFactor::One,
                dst_factor: wgpu::BlendFactor::OneMinusSrcAlpha,
                operation: wgpu::BlendOperation::Add,
            },
        };

        let make_particles = |blend: wgpu::BlendState, label: &str| {
            device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
                label: Some(label),
                layout: Some(&particle_layout),
                vertex: wgpu::VertexState {
                    module: &shader,
                    entry_point: Some("particle_vs"),
                    buffers: &[Some(instance_layout.clone())],
                    compilation_options: Default::default(),
                },
                fragment: Some(wgpu::FragmentState {
                    module: &shader,
                    entry_point: Some("particle_fs"),
                    targets: &[Some(wgpu::ColorTargetState {
                        format,
                        blend: Some(blend),
                        write_mask: wgpu::ColorWrites::ALL,
                    })],
                    compilation_options: Default::default(),
                }),
                primitive: wgpu::PrimitiveState {
                    topology: wgpu::PrimitiveTopology::TriangleStrip,
                    ..Default::default()
                },
                depth_stencil: None,
                multisample: wgpu::MultisampleState::default(),
                multiview_mask: None,
                cache: None,
            })
        };
        let additive_pipeline = make_particles(additive, "additive");
        let normal_pipeline = make_particles(premultiplied_over, "normal");

        let title_pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("title"),
            layout: Some(&title_pipeline_layout),
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("title_vs"),
                buffers: &[],
                compilation_options: Default::default(),
            },
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("title_fs"),
                targets: &[Some(wgpu::ColorTargetState {
                    format,
                    blend: Some(premultiplied_over),
                    write_mask: wgpu::ColorWrites::ALL,
                })],
                compilation_options: Default::default(),
            }),
            primitive: wgpu::PrimitiveState {
                topology: wgpu::PrimitiveTopology::TriangleStrip,
                ..Default::default()
            },
            depth_stencil: None,
            multisample: wgpu::MultisampleState::default(),
            multiview_mask: None,
            cache: None,
        });

        let capacity = 4096;
        let instances = device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("instances"),
            size: (capacity * std::mem::size_of::<Instance>()) as u64,
            usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });

        Ok(Renderer {
            surface,
            device,
            queue,
            config,
            globals,
            globals_group,
            additive: additive_pipeline,
            normal: normal_pipeline,
            title_pipeline,
            title_layout,
            title: None,
            instances,
            capacity,
        })
    }

    pub fn resize(&mut self, width: u32, height: u32) {
        if width == 0 || height == 0 || (width == self.config.width && height == self.config.height) {
            return;
        }
        self.config.width = width;
        self.config.height = height;
        self.surface.configure(&self.device, &self.config);
    }

    pub fn set_title(&mut self, image: &TitleImage) {
        let size = wgpu::Extent3d { width: image.width as u32, height: image.height as u32, depth_or_array_layers: 1 };
        let texture = self.device.create_texture(&wgpu::TextureDescriptor {
            label: Some("title sdf"),
            size,
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: wgpu::TextureFormat::R8Unorm,
            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,
            view_formats: &[],
        });
        self.queue.write_texture(
            wgpu::TexelCopyTextureInfo {
                texture: &texture,
                mip_level: 0,
                origin: wgpu::Origin3d::ZERO,
                aspect: wgpu::TextureAspect::All,
            },
            &image.texels,
            wgpu::TexelCopyBufferLayout {
                offset: 0,
                bytes_per_row: Some(image.width as u32),
                rows_per_image: Some(image.height as u32),
            },
            size,
        );
        let view = texture.create_view(&Default::default());
        let sampler = self.device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("title"),
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });
        let params = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("title params"),
            size: std::mem::size_of::<TitleParams>() as u64,
            usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let bind_group = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("title"),
            layout: &self.title_layout,
            entries: &[
                wgpu::BindGroupEntry { binding: 0, resource: params.as_entire_binding() },
                wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::TextureView(&view) },
                wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::Sampler(&sampler) },
            ],
        });
        self.title = Some(TitleGpu {
            bind_group,
            params,
            half: [image.width as f32 / 2.0, image.height as f32 / 2.0],
            ink: [image.ink_w, image.ink_h],
        });
    }

    /// Draw one frame. `logical` is the overlay size in surface coordinates.
    pub fn render(
        &mut self,
        logical: (f32, f32),
        time: f32,
        fade: f32,
        glow: &[Instance],
        paint: &[Instance],
        top: &[Instance],
        pose: Option<&TitlePose>,
    ) -> Result<(), String> {
        let total = glow.len() + paint.len() + top.len();
        if total > self.capacity {
            self.capacity = total.next_power_of_two();
            self.instances = self.device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("instances"),
                size: (self.capacity * std::mem::size_of::<Instance>()) as u64,
                usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
        }
        let stride = std::mem::size_of::<Instance>() as u64;
        let mut offset = 0u64;
        for list in [glow, paint, top] {
            if !list.is_empty() {
                self.queue.write_buffer(&self.instances, offset * stride, bytemuck::cast_slice(list));
            }
            offset += list.len() as u64;
        }
        self.queue.write_buffer(
            &self.globals,
            0,
            bytemuck::bytes_of(&Globals { screen: [logical.0, logical.1], time, fade }),
        );
        if let (Some(title), Some(pose)) = (&self.title, pose) {
            let params = TitleParams {
                a: [pose.cx, pose.cy, title.half[0], title.half[1]],
                b: [pose.rotation, pose.scale, time, pose.alpha],
                c: [title.ink[0], title.ink[1], crate::title::PAD as f32, SDF_MIN],
                d: [SDF_RANGE, 0.0, 0.0, 0.0],
            };
            self.queue.write_buffer(&title.params, 0, bytemuck::bytes_of(&params));
        }

        let frame = match self.surface.get_current_texture() {
            wgpu::CurrentSurfaceTexture::Success(frame) | wgpu::CurrentSurfaceTexture::Suboptimal(frame) => frame,
            wgpu::CurrentSurfaceTexture::Timeout | wgpu::CurrentSurfaceTexture::Occluded => return Ok(()),
            wgpu::CurrentSurfaceTexture::Outdated | wgpu::CurrentSurfaceTexture::Lost => {
                self.surface.configure(&self.device, &self.config);
                return Ok(());
            }
            other => return Err(format!("surface: {other:?}")),
        };
        let view = frame.texture.create_view(&Default::default());
        let mut encoder = self.device.create_command_encoder(&Default::default());
        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("show"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                ..Default::default()
            });
            pass.set_bind_group(0, &self.globals_group, &[]);
            pass.set_vertex_buffer(0, self.instances.slice(..));

            let (g, p, t) = (glow.len() as u32, paint.len() as u32, top.len() as u32);
            if g > 0 {
                pass.set_pipeline(&self.additive);
                pass.draw(0..4, 0..g);
            }
            if p > 0 {
                pass.set_pipeline(&self.normal);
                pass.draw(0..4, g..g + p);
            }
            if let (Some(title), Some(_)) = (&self.title, pose) {
                pass.set_pipeline(&self.title_pipeline);
                pass.set_bind_group(1, &title.bind_group, &[]);
                pass.draw(0..4, 0..1);
            }
            if t > 0 {
                pass.set_pipeline(&self.additive);
                pass.draw(0..4, g + p..g + p + t);
            }
        }
        self.queue.submit([encoder.finish()]);
        self.queue.present(frame);
        Ok(())
    }
}
